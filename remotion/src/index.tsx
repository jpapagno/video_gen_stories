import {Composition, registerRoot} from 'remotion';
import {Opening} from './Opening';
import {ChairTest, chairDuration, chairSchema} from './ChairTest';
import {fps, height, schema, timeline, width} from './timeline';

function Root() {
  return (<>
    <Composition id="CozyBurrowOpening" component={Opening} width={width} height={height} fps={fps}
      durationInFrames={1032} schema={schema}
      calculateMetadata={({props}) => ({durationInFrames: timeline(props).total})}
      defaultProps={{
        entranceSeconds: 6,
        approachSeconds: 5.458333333333333,
        recordSeconds: 3.7916666666666665,
        chairSeconds: 6.333333333333333,
        cubsSeconds: 10.541666666666666,
        pageSeconds: 9.041666666666666,
        revealSeconds: 1.8333333333333333,
        welcomeOffsetSeconds: 1.1,
        chapterOffsetSeconds: -1.5833333333333333,
        guitarOffsetSeconds: 1.4583333333333333,
        chapterVoiceSeconds: 6.72,
        voiceVolume: .94,
        guitarVolume: .79,
        ambienceVolume: 1,
        welcomeAudio: 'cozy-burrow/welcome.wav',
        chapterAudio: 'cozy-burrow/chapter-one.wav',
        guitarAudio: 'cozy-burrow/guitar.wav',
        chapterTitle: 'Chapter One',
        leftPage: 'Once upon a time,\nbeyond a quiet lake,\nan amber window burned\nlong after dusk.',
        rightPage: 'A little light can wait\na very long time\nfor the right person\nto come along.',
        storyArtwork: 'cozy-burrow/story.png',
      }} />
    <Composition id="CozyBurrowChairTest" component={ChairTest} width={width} height={height} fps={fps}
      durationInFrames={120} schema={chairSchema}
      calculateMetadata={({props})=>({durationInFrames:chairDuration(props)})}
      defaultProps={{walkSeconds:1.5,climbSeconds:1.8,settleSeconds:1.03,holdSeconds:.67,
        cameraPush:.14,guitarVolume:.55,showPawTargets:false}} />
  </>);
}

registerRoot(Root);
