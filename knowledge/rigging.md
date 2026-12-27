# Rigging and skinning

## Before the first joint
- What must it do, and where does it go (game engine, film)? The engine sets the joint count, the number of influences per point and the root.
- Clean mesh first: no history, frozen transforms, real size, relaxed A or T pose, standing on the ground in the middle.
- An automatic rig (AdvancedSkeleton, mGear, HumanIK) saves days for people and animals. Build by hand for props, machines, tails and special creatures.

## Joints
- Place them where the real joint turns, not in the middle of the mesh by eye: the knee slightly behind the front, the elbow near the back, the shoulder well inside, hips wide of the middle. Look from two sides.
- Elbow and knee get a small bend in the direction they fold. A perfectly straight limb makes IK flip.
- Orient: one axis down the bone, the bend axis the same on the whole limb. Shoulder, elbow and wrist lie in one plane. Mirror with behaviour, so both sides turn the same way.
- After orienting: rotate and scale zero, no rotate axis values, the end joint oriented like its parent.
- Names with side and part: arm_L_01_jnt. Never two of the same name.
- Forearm and thigh need twist joints, or the wrist folds like a sweet wrapper.

## Controls
- A control changes the joint through constraints or connections. Each has a group above it that holds its place, so every channel rests at 0.
- Lock and hide what must not be used. Left blue, right red, middle yellow.
- IK for feet and for hands that hold on, FK for hands that swing. Give both and a switch.
- The pole control lies in the plane of the limb, in front of the knee or behind the elbow, about one limb length away.
- One main control moves everything, and one place scales everything.
- Test at extreme poses before skinning: arm up, forward, back, deep squat, twisted spine.

## Skinning
1. Bind only the joints that deform, with 4 influences at most for games. Geodesic voxel or closest in hierarchy is a good start.
2. Block weights first: each area 100 percent to one joint, hard borders. Then smooth only the borders.
3. Work from the body's middle outward: hips, spine, shoulders, then limbs, then fingers.
4. Paint in a pose, not in the rest pose: put a few test keys on the joint and go through them while painting.
5. One side, then mirror.
6. Clean: remove weights below 0.01, limit influences, make every point add up to 1.
- Stiff things (armour, buckles, eyes, teeth) follow one joint 100 percent.
- Volume lost at elbow, knee or shoulder: first joint position, then loops in the mesh, then weights, only then a corrective shape or helper joint.

## Looks wrong, usual cause
| Looks | Cause |
|---|---|
| knee or elbow bends sideways | pole control out of the limb's plane, or joints not in one plane |
| limb flips | straight limb, or a rotate order that locks: put the widest turn last |
| points stay behind | no weight, or weight on a far joint |
| mesh moves twice | it hangs under the rig and is skinned too: put it in a group that does not move |
| shoulder caves in | joint too low or too far out, chest and clavicle weights missing |

## Before you hand over
Every control at 0 brings the bind pose back, nothing breaks at the extreme poses, both sides match, the scale control works, no leftover nodes, clear layers for controls, joints and mesh.

Official pages: Autodesk Maya help, "Character animation", "Skeletons" and "Skinning".
