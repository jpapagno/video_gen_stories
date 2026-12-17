"""Replay Qwen 0.1.1's fixed 15-codebook predictor without changing sampling."""

from importlib.metadata import version
from types import SimpleNamespace


def supported():
    return version("qwen-tts") == "0.1.1" and version("transformers") == "4.57.3"


def install_predictor(model, strategy):
    """Install a predictor on this model instance and return its original method."""
    import torch
    from transformers import TemperatureLogitsWarper, TopKLogitsWarper, TopPLogitsWarper

    if not supported():
        raise RuntimeError("The experimental predictor requires Qwen TTS 0.1.1 and Transformers 4.57.3")
    predictor = model.model.talker.code_predictor
    original = predictor.generate
    graphs = {}
    processors = {}

    def sample(inputs, count, do_sample, filters):
        output = predictor(inputs_embeds=inputs, use_cache=True)
        tokens = []
        for step in range(count):
            if step:
                output = predictor(input_ids=tokens[-1], use_cache=True,
                                   past_key_values=output.past_key_values,
                                   generation_steps=output.generation_steps)
            logits = output.logits[:, -1, :].to(dtype=torch.float32, copy=True)
            if do_sample:
                for process in filters:
                    logits = process(None, logits)
                token = torch.multinomial(torch.softmax(logits, dim=-1), 1)
            else:
                token = torch.argmax(logits, dim=-1, keepdim=True)
            tokens.append(token)
        return torch.cat(tokens, dim=1)

    def generate(*, inputs_embeds, max_new_tokens, do_sample, top_k, top_p, temperature, **options):
        if max_new_tokens != 15 or options != {"output_hidden_states": True, "return_dict_in_generate": True}:
            raise RuntimeError("The fixed Qwen predictor received an unsupported generation request")
        sampling = (temperature, top_k, top_p)
        if sampling not in processors:
            filters = []
            if temperature != 1:
                filters.append(TemperatureLogitsWarper(temperature))
            if top_k > 0:
                filters.append(TopKLogitsWarper(top_k))
            if top_p < 1:
                filters.append(TopPLogitsWarper(top_p))
            processors[sampling] = filters
        filters = processors[sampling]
        if strategy == "fixed":
            return SimpleNamespace(sequences=sample(inputs_embeds, max_new_tokens, do_sample, filters))

        key = (inputs_embeds.shape, inputs_embeds.dtype, inputs_embeds.device, do_sample, sampling)
        if key not in graphs:
            graph = torch.cuda.CUDAGraph()
            static_input = inputs_embeds.clone()
            stream = torch.cuda.Stream(device=inputs_embeds.device)
            current = torch.cuda.current_stream(inputs_embeds.device)
            stream.wait_stream(current)
            rng = torch.cuda.get_rng_state(inputs_embeds.device)
            try:
                with torch.cuda.stream(stream):
                    for _ in range(2):
                        sample(static_input, max_new_tokens, do_sample, filters)
                current.wait_stream(stream)
                with torch.cuda.graph(graph):
                    result = sample(static_input, max_new_tokens, do_sample, filters)
            finally:
                # Warmup and capture must leave this narration's seeded RNG unchanged.
                torch.cuda.set_rng_state(rng, device=inputs_embeds.device)
            graphs[key] = (graph, static_input, result)
        graph, static_input, result = graphs[key]
        static_input.copy_(inputs_embeds)
        graph.replay()
        return SimpleNamespace(sequences=result)

    predictor.generate = generate
    return original
