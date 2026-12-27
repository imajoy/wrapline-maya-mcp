# Modeling

## Before the first polygon
- Name the use: game, film, print or background. It decides the polygon count and how clean the mesh must be.
- Real size in the scene unit (Maya: 1 unit = 1 cm). A man is about 175 to 180, a door 200 to 210, a chair seat 45, a katana about 100 in total length. Put a cube of the known size beside it.
- Two references at least: one front or side for proportions, one three-quarter for depth. Measure proportions as shares of the height, do not guess.
- List the parts, biggest first, and which of them move. Parts that move are separate meshes with their pivot on the axis they turn around.

## Order of work
1. Block-out: primitives only, the whole object, right size. Check the silhouette from front, side and three-quarter. Do not go on while the silhouette is wrong.
2. Main shapes: extrude, bridge, bevel, mirror. Work on one half and mirror when it is symmetrical (polyMirrorFace, then merge the middle line).
3. Second shapes: panels, seams, handles, folds.
4. Small detail only where the camera sees it. In games most of it belongs in the normal map.
5. Clean-up, then UVs, then materials.

## Commands that carry most jobs
- Build: polyCube, polyCylinder, polyPlane, polySphere, with few divisions.
- Shape: polyExtrudeFacet (keepFacesTogether=True, localTranslateZ or thickness, offset), polyBevel3 (offsetAsFraction, segments), polyBridgeEdge, polySplitRing for a new loop, polyMergeVertex (distance), polyCut.
- Combine: polyUnite, polyCBoolOp (1 union, 2 difference, 3 intersection). After a boolean always clean the cut edge: it leaves faces with many sides.
- Soften: polySoftEdge(angle=30) for hard surface, angle=180 for organic.
- Reduce: polyReduce(percentage, keepQuadsWeight). Rebuild a sculpt: polyRemesh, then polyRetopo(targetFaceCount) in Maya 2022 or newer.
- When it is ready: delete history, freeze transforms, sensible pivot, clear names (sword_blade_geo).

## Rounded edges
- Nothing real has a perfectly sharp edge. A small bevel catches the light and makes it look real: about 0.5 to 2 percent of the part's size, 1 segment for games, 2 or 3 for close-ups.
- Smoothed models: two support loops near each edge. Close loops give a tight edge, wide loops a soft one.

## Meshes that bend
- Loops go around the limb, across the direction it bends. At least three loops at elbow, knee and finger joints, one on the bend and one on each side; shoulder and hip need more.
- Rings around the eyes and the mouth, connected to the cheeks and the jaw.
- Four-sided faces where it bends. Triangles are fine on stiff or hidden areas. No faces with five or more sides on anything that bends or gets smoothed.
- Points where three or five edges meet belong on stiff, flat areas, never in a joint.
- Model in a relaxed A or T pose, arms and fingers slightly bent, so skinning has a middle position.

## Polygon budget
The project's own number always wins. Without one, ask where it will be seen, or start low: spend polygons on the silhouette and the parts that bend, not on flat faces. A loop that changes neither silhouette nor bend can go.

## Clean before you hand over
No holes that should be closed, no edges shared by three faces, no doubled faces, no zero-size faces, all faces pointing outward, no negative scale, no leftover history, every mesh named.

## Looks wrong, usual cause
| Looks | Cause |
|---|---|
| black or odd shading | faces turned inside out, locked normals, a face with many sides that is not flat |
| pinching when smoothed | too many edges in one point, loops too close |
| a groove, panel line or blade edge does not show | its edges are soft: harden the edges that turn the form, by hand, angle alone misses shallow shapes |
| flat, like a toy | no bevels, everything the same thickness, no size contrast |
| wrong but hard to say why | proportions: go back to the block-out beside the reference |

Official pages: Autodesk Maya help, "Polygonal Modeling" and "Mesh menu".
