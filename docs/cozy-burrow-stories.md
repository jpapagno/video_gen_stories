# Cozy Burrow Stories

Cozy Burrow Stories is the proposed channel name. A sleepy fox in a sage cardigan welcomes listeners into an earthen burrow where three fox cubs gather for a bedtime story. The burrow is the recurring setting. The world inside the book changes with each episode.

## Opening animation

1. The fox follows a woodland path home at dusk. Light from the burrow spills under the tree roots, and the camera follows him through the doorway.
2. Inside, an ember-lit hearth warms the room. The fox crosses to the walnut record player, rises to reach the needle, and starts a record. The camera moves in with him, then follows him across the room to the chair.
3. Soft fingerpicked guitar draws the cubs to the quilt one by one. One sits alert, another lies down drowsily, and the third curls up asleep. Wizard V2 invites the listener to follow the fox inside and later reads the first line of the book.
4. A page turns to a handwritten “Chapter One” beginning with “Once upon a time.” The ink and paper dissolve into the episode’s first scene. The guitar carries across the transition and can continue as a background bed.

For the first opening, the record player is the recurring ritual and the fire is already lit. The page reveals an original lakeside school and observatory as an example of a magical bedtime setting. Visual direction is hand-painted watercolor and gouache, with muted dusk colors outdoors and soft firelight inside.

## Production files

- [Editable Remotion Studio project](../remotion/README.md)
- [Illustration plates and source prompts](../assets/cozy-burrow/prompts.md)
- [Opening renderer](../animation/cozy_burrow_v3.py)
- [Rendered opening](../outputs/cozy-burrow/v3/cozy-burrow-intro-v3.mp4)
- [Original guitar bed](../outputs/cozy-burrow/v3/guitar-bed.wav)

To render another copy with the saved Wizard V2 profile, choose a new output folder and run these commands from the repository root.

```powershell
.venv-qwen\Scripts\python -m voice narrate assets/cozy-burrow/elder-welcome.txt --profile wizard-v2 --out outputs/cozy-burrow-render/welcome.wav
.venv-qwen\Scripts\python -m voice narrate assets/cozy-burrow/chapter-one.txt --profile wizard-v2 --out outputs/cozy-burrow-render/chapter-one.wav
.venv\Scripts\python -m animation.cozy_burrow_v3 --welcome outputs/cozy-burrow-render/welcome.wav --chapter outputs/cozy-burrow-render/chapter-one.wav --out outputs/cozy-burrow-render
```
