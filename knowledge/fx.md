# FX

## Think first
- What is the story, and how long? Every effect has a start, a peak and an end: fast in, slow out.
- What does it weigh and how big is it? Big things move slowly on screen. Wrong scale is the main reason effects look like toys.
- Two references at real speed. Note: seconds from start to peak, height at the peak, how it breaks up, how it fades.
- Layers: main shape, second shape a little later, small bits, dust, light. One layer alone always looks cheap.
- Choose the cheapest way that reads: keyed meshes or MASH, then particles, then a simulation.

## Safe order
1. Save a new version of the scene.
2. Playback set to "play every frame", otherwise simulations are wrong. Start the solver at the first frame of the timeline.
3. Low resolution first. Get timing and size right, then raise the quality once.
4. Give moving things a run-up: 10 to 20 frames before the shot from a rest pose.
5. Always go forward from the start frame, never jump about the timeline.
6. Cache when it is right, then work on from the cache.
Raise one setting at a time. Doubling the resolution of smoke makes eight times the work.

## Which tool
| Want | Use |
|---|---|
| cloth, flags, capes | nCloth on the Nucleus solver |
| sparks, rain, dust, swarms | nParticle, or MASH with Trails |
| debris, breaking things | Bullet or MASH Dynamics; pre-cut the mesh |
| smoke, fire, explosion | Bifrost Aero; Maya Fluids for small, old-style effects |
| splash, pour, sea | Bifrost liquid; for calm water a plane with a wave texture |
| energy, magic, trails | meshes with an animated emissive material plus a few particles |

## Nucleus: cloth and particles
- Nucleus reads one scene unit as one metre. In a normal centimetre scene set nucleus.spaceScale to 0.01, otherwise everything falls as if it were a hundred times bigger. Lift on the cloth then goes down by the same factor.
- Quality: nucleus.subSteps 3 to start, 8 to 12 for fast characters; maxCollisionIterations at least as high as subSteps, higher for dense cloth.
- Cloth mesh: even quads, no triangles, 2,000 to 8,000 faces first; smooth it afterwards. A stiff look comes from bigger faces and more bend resistance, not from more stretch resistance.
- Thickness: collider and cloth together a little less than the length of one cloth edge. Too thick floats or jitters, too thin goes through.
- Start values: cotton: stretch 35, compression 10, bend 0.3, mass 0.6, damp 0.3. Silk: stretch 60, bend 0.05, mass 0.2, damp 0.1. Leather: stretch 80, bend 10, mass 1.5, damp 2. Denim: stretch 50, bend 0.6, mass 1, damp 0.4.
- Collide only with what it touches, and with a low-resolution body.
- Hold a cape with a point-to-surface constraint, not with friction.
- Goes through the body: check the start pose first, then subSteps, then thickness.

## Sparks, dust, rain
- Sparks: 0.2 to 0.6 seconds of life, start fast, strong drag, gravity on, streaks along the motion, colour from white over orange to dark red.
- Dust from a foot: a ring that spreads low, slows down within 5 frames, rises a little and fades in 20 to 40.
- Give every particle its own life, size and speed (random 30 to 50 percent), or it looks like a pattern.
- Set a maximum count before you play.

## Smoke, fire, explosion
- Explosion: flash 1 to 2 frames, fire grows fast for 4 to 8 and is gone after about 15, smoke goes on rising and slowing for seconds, debris flies ahead of the smoke, dust follows on the ground.
- Fire: bright at the bottom, torn at the top, tongues 0.1 to 0.3 seconds. Smoke starts where the flame ends.
- Rolling smoke needs a voxel size of about a hundredth of the effect's height for a first look.
- Keep the box only as large as the effect.

## Breaking things
- Uneven pieces: a few big, more medium, many small, smallest near the hit.
- Pieces near the hit start first, the rest 1 to 3 frames later. Heavy parts turn slowly.
- After the hit: small bits, then dust, then one last piece that falls late.

## Before you show it
Reads in one look without lighting? Peak on the right frame? Nothing starts or ends in one frame? Scale right beside a person? Cached, and the cache saved with the project?

Official pages: Autodesk Maya help, "Nucleus", "nCloth", "nParticles" and "Bifrost".
