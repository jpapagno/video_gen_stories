export type Point = readonly [number, number];
type Key = readonly [time: number, value: number];
type PawKey = readonly [time: number, x: number, y: number];
type Row = readonly [x: number, y: number, radius: number, weight: number];

export const hipOrigin: Point = [744,350];
export const scale = .223;
const front: Row[] = [[1247,299,103,0],[1243,411,123,.08],[1208,533,91,.26],
  [1211,662,77,.59],[1225,758,81,.88],[1250,846,95,1]];
const hind: Row[] = [[745,223,144,0],[733,363,156,.09],[721,498,140,.26],
  [647,608,117,.47],[581,728,81,.74],[601,843,93,1]];

export const limit = (v: number) => Math.min(1, Math.max(0, v));
export const ease = (v: number) => {const x = limit(v); return x*x*(3-2*x);};
export const arc = (t: number, from: number, to: number) => Math.sin(Math.PI*limit((t-from)/(to-from)));

// Measured against the 1280 × 720 room plate. Enter through the opening between the arms.
export const opening = {left:842,right:968,front:392,floor:548,armBottom:458};
export const clearsChair = ([x,y]: Point) =>
  y>=opening.armBottom || (x>=opening.left && x<=opening.right);

export function pawTilt(t: number, index: number) {
  const hold = index===1 ? [1.98,2.72] : index===3 ? [2.11,2.83] : [0,0];
  if ((t>=hold[0] && t<=hold[1]) || t>=3.62) return 0;
  return (index%2 ? -9 : 8)*arc(t,index%2 ? 1.54 : 2.38,index%2 ? 2.10 : 3.15);
}
const walkStart = 554;
const walkDistance = 202;
const walkTime = 1.5;

function keyframe(t: number, keys: Key[]) {
  for (let i=1;i<keys.length;i++) {
    if (t<=keys[i][0]) {
      const [start,a] = keys[i-1];
      const [end,b] = keys[i];
      return a+(b-a)*ease((t-start)/(end-start));
    }
  }
  return keys[keys.length-1][1];
}

function motionCurve(t: number, keys: Key[]) {
  const slope = (i: number) => {
    if (i===keys.length-1) return 0;
    const after = (keys[i+1][1]-keys[i][1])/(keys[i+1][0]-keys[i][0]);
    if (i===0) return after;
    const before = (keys[i][1]-keys[i-1][1])/(keys[i][0]-keys[i-1][0]);
    return before*after>0 ? 2*before*after/(before+after) : 0;
  };
  for (let i=1;i<keys.length;i++) {
    const [start,a] = keys[i-1];
    const [end,b] = keys[i];
    if (t<=end) {
      const x = limit((t-start)/(end-start));
      const x2 = x*x;
      const x3 = x2*x;
      return (2*x3-3*x2+1)*a+(-2*x3+3*x2)*b
        +(x3-2*x2+x)*slope(i-1)*(end-start)+(x3-x2)*slope(i)*(end-start);
    }
  }
  return keys[keys.length-1][1];
}

function walkPaw(t: number, isFront: boolean, far: boolean): Point {
  const distance = walkDistance*t/walkTime;
  const phase = ((distance/86)+(isFront ? .27 : 0)+(far ? .5 : 0))%1;
  const duty = .64;
  const swing = limit((phase-duty)/(1-duty));
  const offset = (phase<duty ? duty/2-phase : (ease(swing)-.5)*duty)*86;
  return [walkStart+distance+(isFront ? 112 : -32)+offset-(far ? 6 : 0),
    opening.floor-22*Math.sin(swing*Math.PI)-(far ? 8 : 0)];
}

const paths: PawKey[][] = [
  [[1.86,778,540],[2.35,778,540],[2.54,826,514],[2.73,854,469],[3.02,858,386],[3.53,865,379]],
  [[1.71,891,488],[1.98,918,366],[2.72,918,366],[3.00,922,351],[3.31,924,371]],
  [[1.89,795,548],[2.46,795,548],[2.66,839,511],[2.85,869,468],[3.13,874,392],[3.58,877,386]],
  [[1.77,901,486],[2.11,936,380],[2.83,936,380],[3.13,945,356],[3.51,950,382]],
];

export function pawsAt(t: number): Point[] {
  return paths.map((path,i)=>{
    const front = i%2===1;
    const far = i<2;
    if (t<walkTime) return walkPaw(t,front,far);
    const keys = [[walkTime,...walkPaw(walkTime,front,far)] as const,...path];
    return [keyframe(t,keys.map(([when,x])=>[when,x])),keyframe(t,keys.map(([when,,y])=>[when,y]))];
  });
}

export function motionAt(t: number) {
  const hip: Point = t < walkTime
    ? [walkStart+walkDistance*t/walkTime,437-1.45*Math.cos(t*16.5)]
    : [motionCurve(t,[[1.5,756],[1.78,798],[2.11,820],[2.46,827],[2.82,851],[3.18,874],[3.55,877],[4.4,875]]),
      motionCurve(t,[[1.5,435.67],[1.78,441],[2.11,425],[2.46,422],[2.82,365],[3.18,325],
        [3.62,343],[3.84,346],[4.4,339]])];
  const angle = motionCurve(t,[[1.5,0],[1.84,-26],[2.13,-47],[2.53,-44],[2.91,-27],
    [3.14,-21],[3.61,-42],[3.88,-47],[4.38,-43]]);
  const head = -.91*angle+1.8*Math.sin(t*5.7)*(1-ease((t-1.5)/.6))
    +keyframe(t,[[1.5,0],[2.2,-7],[3.22,3],[4.1,9],[4.9,19]]);
  const settling = Math.max(0,t-3.46);
  const tail = 2.7*Math.sin(t*8.8)*(1-ease((t-1.45)/.7))+14*arc(t,1.9,3.2)
    -12*ease((t-3.33)/.7)+8*Math.sin(settling*9.5)*Math.exp(-3.4*settling);
  const breath = Math.sin((t-4.17)*4.2)*.7*ease((t-4.06)/.42);
  return {hip,angle,head,tail,breath};
}

export function toFox(point: Point, hip: Point, angle: number): Point {
  const radians = angle*Math.PI/180;
  const [x,y] = [point[0]-hip[0],point[1]-hip[1]];
  return [hipOrigin[0]+(x*Math.cos(radians)+y*Math.sin(radians))/scale,
    hipOrigin[1]+(-x*Math.sin(radians)+y*Math.cos(radians))/scale];
}

export function legMesh(target: Point, near: boolean, isFront: boolean, tuck: number) {
  const rest = isFront ? front : hind;
  const [px,py] = rest[rest.length-1];
  const top = rest[0][1];
  const compression = ease((730-target[1])/235);
  const start = top-(near ? 0 : 15);
  const source: Point[][] = [];
  const pose: Point[][] = [];
  for (const [x,y,radius,weight] of rest) {
    const joint = Math.sin(Math.PI*weight);
    const delay = joint*((isFront ? -22 : 75)*tuck+(isFront ? -78 : 35)*compression);
    const width = radius*(1+(isFront ? -.05 : .13)*joint*tuck);
    const dx = x+(target[0]-px)*weight+delay-(near ? 0 : 22*(1-weight));
    const natural = y+(target[1]-py)*weight-(near ? 0 : 15*(1-weight));
    const flexed = start+(target[1]-start)*(y-top)/(py-top);
    const dy = natural+(flexed-natural)*compression;
    source.push([[x-radius,y],[x+radius,y]]);
    pose.push([[dx-width,dy],[dx+width,dy]]);
  }
  return {source,pose};
}
