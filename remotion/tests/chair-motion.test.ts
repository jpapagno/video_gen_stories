import assert from 'node:assert/strict';
import test from 'node:test';
import {clearsChair, ease, legMesh, motionAt, opening, pawsAt, pawTilt, toFox, type Point} from '../src/chair-motion.ts';

// Check between output frames as well, so a retimed shot cannot expose a hidden crossing.
const times = Array.from({length: 1201}, (_, frame) => frame / 240);

test('the old side-entry paw position hits the chair arm', () => {
  assert.equal(clearsChair([774,400]), false);
  assert.equal(clearsChair([936,380]), true);
});

test('the new paws clear both chair arms throughout the climb', () => {
  for (const t of times) {
    for (const [i,paw] of pawsAt(t).entries()) {
      assert.ok(clearsChair(paw), `Paw ${i} is outside the chair opening at ${t.toFixed(3)}s: ${paw}`);
    }
  }
});

test('both forepaws stay planted while the hind legs push off', () => {
  const planted = pawsAt(2.2);
  for (const t of times.filter((t)=>t>=2.12 && t<=2.71)) {
    const paws = pawsAt(t);
    assert.deepEqual(paws[1],planted[1]);
    assert.deepEqual(paws[3],planted[3]);
    assert.equal(pawTilt(t,1),0);
    assert.equal(pawTilt(t,3),0);
  }
  assert.ok(pawsAt(2.72)[2][1]<opening.floor-10);
});

const span = (rows: Point[][]) => rows.slice(1).reduce((length, row, index) => {
  const prior = rows[index];
  return length+Math.hypot((row[0][0]+row[1][0]-prior[0][0]-prior[1][0])/2, row[0][1]-prior[0][1]);
},0);

test('painted leg rows stay in order and hold a believable length', () => {
  for (const t of times) {
    const {hip,angle} = motionAt(t);
    for (const [i,paw] of pawsAt(t).entries()) {
      const target = toFox(paw,hip,angle);
      const {source,pose} = legMesh(target,i>=2,i%2===1,ease((t-2.62)/1.16));
      assert.ok(span(pose)<=1.15*span(source), `Paw ${i} has an overstretched leg at ${t.toFixed(3)}s`);
      for (let row=1;row<pose.length;row++) {
        assert.ok(pose[row][0][1]-pose[row-1][0][1]>=10,
          `Paw ${i} has compressed or inverted painted rows at ${t.toFixed(3)}s`);
      }
      const [a,b] = pose[pose.length-1];
      assert.ok(Math.hypot((a[0]+b[0])/2-target[0], a[1]-target[1])<.001);
    }
  }
});

test('the final hold leaves all four paws resting inside the cushion', () => {
  const final = pawsAt(4.4);
  for (const t of times.filter((t)=>t>=4.4)) assert.deepEqual(pawsAt(t), final);
  for (const [x,y] of final) {
    assert.ok(x>=opening.left && x<=opening.right && y>=355 && y<=opening.front);
  }
});
