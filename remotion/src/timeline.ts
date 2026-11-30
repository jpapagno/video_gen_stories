import {z} from 'zod';
import {zTextarea} from '@remotion/zod-types';

export const fps = 24;
export const width = 1280;
export const height = 720;
export const defaultArtwork = 'cozy-burrow/story.png';

export const shots = [
  {id: 'entrance', label: 'Fox enters the burrow', sourceFrames: 144},
  {id: 'approach', label: 'Walk to the record player', sourceFrames: 131},
  {id: 'record', label: 'Start the record', sourceFrames: 91},
  {id: 'chair', label: 'Walk to the chair', sourceFrames: 152},
  {id: 'cubs', label: 'Cubs gather and settle', sourceFrames: 253},
  {id: 'page', label: 'Turn the page', sourceFrames: 217},
  {id: 'reveal', label: 'Enter the story', sourceFrames: 44},
] as const;

const speedLimits = (frames: number) => z.number().min(frames / fps / 4).max(frames / fps * 4);
const volume = z.number().min(0).max(1);

export const schema = z.object({
  entranceSeconds: speedLimits(144).describe('Entrance shot length in seconds'),
  approachSeconds: speedLimits(131).describe('Walk to the record player length in seconds'),
  recordSeconds: speedLimits(91).describe('Record close-up length in seconds'),
  chairSeconds: speedLimits(152).describe('Walk to the chair length in seconds'),
  cubsSeconds: speedLimits(253).describe('Time for the cubs to gather and settle'),
  pageSeconds: speedLimits(217).describe('Page turn and reading time in seconds'),
  revealSeconds: speedLimits(44).describe('Story reveal length in seconds'),
  welcomeOffsetSeconds: z.number().min(0).max(10).describe('Welcome start from the beginning'),
  chapterOffsetSeconds: z.number().min(-12).max(12).describe('Chapter narration start relative to the page shot'),
  guitarOffsetSeconds: z.number().min(0).max(12).describe('Guitar start relative to the record shot'),
  chapterVoiceSeconds: z.number().min(.25).max(30).describe('How long the guitar stays quiet under the chapter voice'),
  voiceVolume: volume.describe('Wizard V2 narration volume'),
  guitarVolume: volume.describe('Guitar volume'),
  ambienceVolume: volume.describe('Room tone, needle, and paper volume'),
  welcomeAudio: z.string().min(1).describe('Welcome WAV path inside public'),
  chapterAudio: z.string().min(1).describe('Chapter WAV path inside public'),
  guitarAudio: z.string().min(1).describe('Guitar WAV path inside public'),
  chapterTitle: z.string().max(50),
  leftPage: zTextarea().max(260).describe('Left-hand page text, one line per row'),
  rightPage: zTextarea().max(260).describe('Right-hand page text, one line per row'),
  storyArtwork: z.string().min(1).describe('Story image path inside public'),
});

export type OpeningProps = z.infer<typeof schema>;

export const frames = (seconds: number) => Math.round(seconds * fps);

export function timeline(props: OpeningProps) {
  let from = 0;
  const clips = shots.map((shot) => {
    const duration = frames(props[`${shot.id}Seconds`]);
    const clip = {...shot, from, duration, playbackRate: shot.sourceFrames / duration};
    from += duration;
    return clip;
  });
  const record = clips[2];
  const page = clips[5];
  return {
    clips,
    total: from,
    welcomeAt: frames(props.welcomeOffsetSeconds),
    guitarAt: record.from + frames(props.guitarOffsetSeconds),
    chapterAt: Math.max(0, page.from + frames(props.chapterOffsetSeconds)),
    paperAt: page.from + Math.round(13 / page.playbackRate),
  };
}
