import {useId} from 'react';
import {AbsoluteFill, Html5Audio, Img, interpolate, staticFile, useCurrentFrame} from 'remotion';
import {z} from 'zod';
import {fps, frames, height, width} from './timeline';
import {arc, ease, hipOrigin, legMesh, motionAt, opening, pawsAt, pawTilt, scale, toFox, type Point} from './chair-motion';

const textureWidth = 1774;
const textureHeight = 887;
const parts = ['room','cushion','body','head','tail','front','hind','far-front','far-hind',
  'front-foot','hind-foot','far-front-foot','far-hind-foot'] as const;
const asset = (name: string) => staticFile(`cozy-burrow/chair-rig/${name}.png`);
export const chairSchema = z.object({
  walkSeconds: z.number().min(.5).max(5).describe('Time to walk up to the chair'),
  climbSeconds: z.number().min(.5).max(5).describe('Time from forepaw contact to reaching the cushion'),
  settleSeconds: z.number().min(.4).max(4).describe('Time for the fox to lower his weight and settle'),
  holdSeconds: z.number().min(.2).max(6).describe('Time to hold on the seated fox'),
  cameraPush: z.number().min(0).max(.5),
  guitarVolume: z.number().min(0).max(1),
  showPawTargets: z.boolean().describe('Show the paw contact points while previewing'),
});
type ChairProps = z.infer<typeof chairSchema>;

export const chairDuration = (p: ChairProps) =>
  frames(p.walkSeconds)+frames(p.climbSeconds)+frames(p.settleSeconds)+frames(p.holdSeconds);

function shotTime(frame: number, p: ChairProps) {
  const ends = [0,frames(p.walkSeconds),frames(p.walkSeconds)+frames(p.climbSeconds),
    frames(p.walkSeconds)+frames(p.climbSeconds)+frames(p.settleSeconds),chairDuration(p)];
  return interpolate(frame,ends,[0,1.5,3.3,4.33,5],{extrapolateRight:'clamp'});
}

function affine(src: Point[], dst: Point[]) {
  const [p,q,r] = src;
  const [u,v,w] = dst;
  const [px,py,qx,qy] = [q[0]-p[0],q[1]-p[1],r[0]-p[0],r[1]-p[1]];
  const det = px*qy-py*qx;
  const fit = (i: number) => {
    const b = v[i]-u[i]; const c = w[i]-u[i];
    const x = (b*qy-c*py)/det;
    const y = (px*c-qx*b)/det;
    return [x,y,u[i]-x*p[0]-y*p[1]];
  };
  const [a,c,e] = fit(0);
  const [b,d,f] = fit(1);
  return `matrix(${a} ${b} ${c} ${d} ${e} ${f})`;
}

function Paint({name, transform, opacity}: {name: string; transform?: string; opacity?: number}) {
  return <image href={asset(name)} width={textureWidth} height={textureHeight}
    preserveAspectRatio="none" transform={transform} opacity={opacity} />;
}

function Leg({target, near, isFront, tuck, id, footAngle}: {
  target: Point; near: boolean; isFront: boolean; tuck: number; id: string; footAngle: number;
}) {
  const name = `${near ? '' : 'far-'}${isFront ? 'front' : 'hind'}`;
  const {source,pose} = legMesh(target,near,isFront,tuck);
  const heel: Point = isFront ? [1253,834] : [591,834];
  return <g>
    {source.slice(0,-1).map((row,i)=>{
      const src = [...row,...source[i+1]];
      const dst = [...pose[i],...pose[i+1]];
      return [[0,1,2],[1,3,2]].map((ids,j)=>{
        const to = ids.map((k)=>dst[k]);
        const mask = `${id}-${i}-${j}`;
        const points = to.map(([x,y])=>`${x},${y}`).join(' ');
        return <g key={mask}>
          <clipPath id={mask} clipPathUnits="userSpaceOnUse"><polygon points={points} stroke="white" strokeWidth={2.5}/></clipPath>
          <g clipPath={`url(#${mask})`}><Paint name={name} transform={affine(ids.map((k)=>src[k]),to)} /></g>
        </g>;
      });
    })}
    <Paint name={`${name}-foot`} transform={`translate(${target[0]} ${target[1]}) rotate(${footAngle}) translate(${-heel[0]} ${-heel[1]})`}/>
  </g>;
}

export function ChairTest(props: ChairProps) {
  const t = shotTime(useCurrentFrame(),props);
  const {hip,angle,head,tail,breath} = motionAt(t);
  const prefix = useId().replace(/[^a-z\d-]/gi,'');
  const paws = pawsAt(t);
  const legs = paws.map((p)=>toFox(p,hip,angle));
  const fox = `translate(${hip[0]} ${hip[1]}) rotate(${angle}) scale(${scale}) translate(${-hipOrigin[0]} ${-hipOrigin[1]})`;
  const tuck = ease((t-2.62)/1.16);
  const compression = 3.4*arc(t,3.39,4.39)+1.2*ease((t-3.6)/.55);
  const cameraZoom = 1.04+props.cameraPush*ease((t-.18)/4.6);
  const cameraX = 610+198*ease(t/3.5);
  const cameraY = 383-21*ease((t-2.2)/2.5);
  const clamp = (v: number, lower: number, upper: number) => Math.min(upper,Math.max(lower,v));
  const x = clamp(width/2-cameraX*cameraZoom,width-width*cameraZoom,0);
  const y = clamp(height/2-cameraY*cameraZoom,height-height*cameraZoom,0);
  return <AbsoluteFill style={{backgroundColor:'#312014',overflow:'hidden'}}>
    <div aria-hidden style={{position:'absolute',opacity:0,pointerEvents:'none'}}>
      {parts.map((name)=><Img key={name} src={asset(name)} width={1} height={1}/>) }
    </div>
    <svg width={width} height={height} style={{position:'absolute',inset:0}}>
      <defs>
        <filter id={`${prefix}-shadow`} x="-50%" y="-150%" width="200%" height="400%"><feGaussianBlur stdDeviation="7"/></filter>
        <radialGradient id={`${prefix}-hearth`}>
          <stop offset="0" stopColor="#ffb95e" stopOpacity=".18"/>
          <stop offset="1" stopColor="#ffb95e" stopOpacity="0"/>
        </radialGradient>
      </defs>
      <g transform={`translate(${x} ${y}) scale(${cameraZoom})`}>
        <image href={asset('room')} width={width} height={height}/>
        <ellipse cx={217} cy={456} rx={207} ry={123} fill={`url(#${prefix}-hearth)`}
          opacity={.55+.16*Math.sin(t*7.1)+.11*Math.sin(t*11.3)}/>
        <ellipse cx={hip[0]+22} cy={opening.floor} rx={109} ry={10} fill="#301c14"
          opacity={.38*(1-ease((t-2.4)/.8))} filter={`url(#${prefix}-shadow)`}/>
        <image href={asset('cushion')} width={width} height={height} y={compression} opacity={ease((t-2.82)/.39)}/>
        <ellipse cx={875} cy={385} rx={68} ry={9} fill="#3f2918" filter={`url(#${prefix}-shadow)`}
          opacity={.38*ease((t-2.51)/.7)}/>
        {paws.map(([px,py],i)=><ellipse key={i} cx={px+3} cy={py} rx={13} ry={3}
          fill="#372419" filter={`url(#${prefix}-shadow)`}
          opacity={.50*Math.max(ease((py-535)/10),.78*ease((opening.front+3-py)/6))} />)}
        <g transform={fox}>
          <Paint name="tail" transform={`translate(648 303) rotate(${tail}) scale(${1-.25*tuck} 1) translate(-648 -303)`}/>
          <Leg target={legs[0]} near={false} isFront={false} tuck={tuck} id={`${prefix}-hind-far`} footAngle={pawTilt(t,0)-angle}/>
          <Leg target={legs[1]} near={false} isFront tuck={tuck} id={`${prefix}-front-far`} footAngle={pawTilt(t,1)-angle}/>
          <Paint name="body" transform={`translate(0 ${breath/scale})`}/>
          <Leg target={legs[2]} near isFront={false} tuck={tuck} id={`${prefix}-hind`} footAngle={pawTilt(t,2)-angle}/>
          <Leg target={legs[3]} near isFront tuck={tuck} id={`${prefix}-front`} footAngle={pawTilt(t,3)-angle}/>
          <Paint name="head" transform={`translate(0 ${breath/scale}) rotate(${head} 1327 291)`}/>
        </g>
        {props.showPawTargets && paws.map(([px,py],i)=><circle key={i} cx={px} cy={py} r={5}
          fill={i<2 ? '#77aab3' : '#ffe0a2'} stroke="#40251b" strokeWidth={1.8}/>)}
      </g>
    </svg>
    <Html5Audio src={staticFile('cozy-burrow/guitar.wav')} trimBefore={frames(3.8)} volume={props.guitarVolume}/>
  </AbsoluteFill>;
}
