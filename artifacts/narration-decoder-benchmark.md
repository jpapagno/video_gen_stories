# Bookkeeper narration benchmark

On the RTX 5080 desktop, replaying Bookkeeper’s code predictor with a CUDA graph rendered eight production passages in **83.9 seconds**, compared with **233.0 seconds** for stock all-GPU Qwen. That is **2.78× faster**. All eight passages matched the reference speech tokens and decoded samples. After assembling the passages and applying the production tempo, EQ and leveling, the **3:04.554** finished tracks had identical PCM.

At the measured rate, four hours of finished narration projects from about **5 hours 3 minutes to 1 hour 49 minutes**. This extrapolates the measured synthesis time against the finished audio duration. It excludes model startup, the final audio finishing pass, drafting, video assembly and publishing. The benchmark did not render all four hours or exercise token-cap recovery.

## Experiments

| Rendering strategy | Timing | Exact match to stock CUDA |
| --- | --- | --- |
| CUDA graph for the code predictor | 83.9 s vs. 233.0 s across 8 passages | Yes. All speech tokens, decoded samples and finished PCM |
| Fixed-length predictor loop without a graph | 181.8 s vs. 204.9 s across 7 passages | Yes. All speech tokens and decoded samples |
| Batch two passages at once | 30.1 s vs. 58.3 s serial | No. Both speech-token sequences and audio lengths changed |
| CUDA graph with one CPU thread | 12.6 s vs. 11.2 s for the four-thread graph | Yes on one passage |
| CUDA graph with cuDNN attention preferred | 21.9 s vs. 11.2 s for the standard graph | No. Speech tokens and audio length changed |
| CUDA graph with static talker cache | 12.2 s vs. 11.2 s for the standard graph after adapting the attention-mask input | No. Speech tokens and audio length changed |
| Stock renderer with cuDNN TF32 disabled | 30.5 s vs. 30.3 s | Speech tokens matched. Decoded samples differed |
| Load the model once for multiple passages | Model initialization took 2.7 s after imports | The graph and stock runs both used a resident model. Startup savings are small beside synthesis time |

The stock predictor accounted for about 73% of the initial measured wall time. Token-to-waveform decoding took around 0.10–0.18 seconds per passage on the GPU. The graph replays the predictor’s fixed 15 steps and retains FP32 logits processing, the existing sampling order, and the same RNG reset for each passage. The surrounding Qwen model and audio decoder use their existing paths.

## Setup and verification

- The desktop ran Windows with an RTX 5080, a Ryzen 9 9900X, PyTorch 2.11.0+cu130, Transformers 4.57.3 and Qwen TTS 0.1.1.
- The sample used eight passages from five stories in production run `production-20261217-104444-aa26ca`, with the saved Fine-tuned Bookkeeper V1 profile. The comparators shared the same text, GPU decoding, weights, voice, and sampling settings. The batching and precision experiments varied only the stated settings.
- Both finished files had PCM SHA-256 `efb226abce359da2fd5d500813bdf799c3082404f6c6d2d46a7a79833eb90d9c`.
- Raw benchmark timings, hashes, logs and the prototype are in `%TEMP%\bookkeeper-render-lab` on this desktop. [Acceleration research](narration-decoder-research.md)

Production uses the stock GPU renderer for new narration on both handoff roles. A partial laptop narration already using a CPU cache can finish from its checkpoint. The CUDA-graph path ran in the benchmark harness only.
