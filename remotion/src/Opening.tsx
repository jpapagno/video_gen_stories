import type {CSSProperties} from 'react';
import {AbsoluteFill, Html5Audio, Img, OffthreadVideo, Sequence, staticFile, useCurrentFrame} from 'remotion';
import {defaultArtwork, fps, frames, height, type OpeningProps, timeline, width} from './timeline';

const asset = (name: string) => staticFile(`cozy-burrow/${name}`);
const clamp = (value: number) => Math.min(1, Math.max(0, value));
const smooth = (value: number) => {
  const v = clamp(value);
  return v * v * (3 - 2 * v);
};

function wrapPage(text: string) {
  return text.split('\n').flatMap((paragraph) => {
    const lines = [''];
    for (const word of paragraph.trim().split(/\s+/)) {
      const current = lines.length - 1;
      const combined = lines[current] ? `${lines[current]} ${word}` : word;
      if (lines[current] && combined.length > 28) lines.push(word);
      else lines[current] = combined;
    }
    return lines;
  }).slice(0, 6);
}

function ChapterInk({chapterTitle, leftPage, rightPage}: OpeningProps) {
  return (
    <svg width={width} height={height} style={{position: 'absolute', inset: 0}} aria-hidden>
      <text x={188} y={203} fill="#562e1d" fontSize={Math.min(73, 1080 / (chapterTitle.length || 1))}
        fontFamily="Vivaldi, Georgia, cursive">
        {chapterTitle}
      </text>
      <path d="M196,224 H513" stroke="#7f4e2a" strokeOpacity={.54} strokeWidth={2} />
      {[leftPage, rightPage].map((paragraph, page) => (
        <text key={page} x={page ? 707 : 188} y={page ? 278 : 298} fill="#562e1d" fontSize={43}
          fontFamily="French Script MT, Segoe Print, cursive">
          {wrapPage(paragraph).map((line, row) => (
            <tspan key={row} x={page ? 707 : 188} dy={row ? 58 : 0}
              textLength={line.length > 28 ? 425 : undefined}
              lengthAdjust="spacingAndGlyphs">{line || ' '}</tspan>
          ))}
        </text>
      ))}
    </svg>
  );
}

function Landscape({file, sourceSeconds, opacity = 1}: {file: string; sourceSeconds: number; opacity?: number}) {
  const zoom = 1.022 + .007 * Math.max(0, sourceSeconds - 29.55);
  return (
    <AbsoluteFill style={{overflow: 'hidden', opacity}}>
      <Img src={staticFile(file)} style={{width, height, objectFit: 'cover',
        transform: `scale(${zoom})`, transformOrigin: '55% 48%'}} />
    </AbsoluteFill>
  );
}

function PageLayers({props, playbackRate}: {props: OpeningProps; playbackRate: number}) {
  const sourceSeconds = (771 + useCurrentFrame() * playbackRate) / fps;
  const turn = smooth((sourceSeconds - 32.1) / 2.32);
  const zoom = 1 + .06 * turn + .97 * smooth((sourceSeconds - 38.55) / 2.28);
  const cropTop = Math.min(height - height / zoom, Math.max(0, .492 * height - height / (2 * zoom)));
  const plane: CSSProperties = {
    transformOrigin: '0 0',
    transform: `translate(${width * (1 - zoom) / 2}px, ${-cropTop * zoom}px) scale(${zoom})`,
  };
  // Wait for the moving leaf to land, so editable ink stays on the paper underneath.
  const ink = smooth((sourceSeconds - 34.34) / .4) * (1 - smooth((sourceSeconds - 38.15) / 2.4));
  const picture = smooth((sourceSeconds - 38.15) / 2.43);
  const intoStory = smooth((sourceSeconds - 40.27) / .89);
  return (
    <AbsoluteFill style={{overflow: 'hidden'}}>
      <AbsoluteFill style={plane}>
        <AbsoluteFill style={{opacity: .88 * ink}}><ChapterInk {...props} /></AbsoluteFill>
        {picture > 0 && <Img src={staticFile(props.storyArtwork)} style={{
          position: 'absolute', left: 140, top: 74, width: 1000, height: 563,
          objectFit: 'cover', opacity: picture,
          maskImage: 'radial-gradient(ellipse 68% 66% at center, black 52%, transparent 100%)',
        }} />}
      </AbsoluteFill>
      {intoStory > 0 && <Landscape file={props.storyArtwork} sourceSeconds={sourceSeconds} opacity={intoStory} />}
    </AbsoluteFill>
  );
}

function CustomReveal({file, playbackRate}: {file: string; playbackRate: number}) {
  return <Landscape file={file} sourceSeconds={(988 + useCurrentFrame() * playbackRate) / fps} />;
}

export function Opening(props: OpeningProps) {
  const {clips, total, welcomeAt, guitarAt, chapterAt, paperAt} = timeline(props);
  const needleAt = Math.max(0, guitarAt - frames(.08));
  const chapterEnd = chapterAt + frames(props.chapterVoiceSeconds);
  return (
    <AbsoluteFill style={{backgroundColor: '#201712', overflow: 'hidden'}}>
      {clips.map((clip) => (
        <Sequence key={clip.id} from={clip.from} durationInFrames={clip.duration} name={clip.label}>
          {clip.id === 'reveal' && props.storyArtwork !== defaultArtwork
            ? <CustomReveal file={props.storyArtwork} playbackRate={clip.playbackRate} />
            : <OffthreadVideo muted src={asset(`${clip.id}.mp4`)} playbackRate={clip.playbackRate}
              style={{width, height}} />}
          {clip.id === 'page' && <PageLayers props={props} playbackRate={clip.playbackRate} />}
        </Sequence>
      ))}
      <Html5Audio src={asset('room.wav')} volume={props.ambienceVolume} name="Burrow ambience" />
      {needleAt < total && <Sequence from={needleAt} durationInFrames={3} name="Needle contact">
        <Html5Audio src={asset('needle.wav')} volume={props.ambienceVolume} />
      </Sequence>}
      {paperAt < total && <Sequence from={paperAt} durationInFrames={20} name="Paper rustle">
        <Html5Audio src={asset('paper.wav')} volume={props.ambienceVolume} />
      </Sequence>}
      {guitarAt < total && <Sequence from={guitarAt} durationInFrames={total - guitarAt} name="Fingerpicked guitar">
        <Html5Audio src={staticFile(props.guitarAudio)} loop volume={(frame) => {
          const absolute = guitarAt + frame;
          const duck = clamp((absolute - chapterAt + .35 * fps) / (.65 * fps))
            * clamp((chapterEnd + .5 * fps - absolute) / (.95 * fps));
          return props.guitarVolume * (1 - .4937 * duck);
        }} />
      </Sequence>}
      {welcomeAt < total && <Sequence from={welcomeAt} name="Wizard V2 welcome">
        <Html5Audio src={staticFile(props.welcomeAudio)} volume={props.voiceVolume} />
      </Sequence>}
      {chapterAt < total && <Sequence from={chapterAt} name="Wizard V2 reads Chapter One">
        <Html5Audio src={staticFile(props.chapterAudio)} volume={props.voiceVolume} />
      </Sequence>}
    </AbsoluteFill>
  );
}
