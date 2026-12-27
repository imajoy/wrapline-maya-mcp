# Texturing and materials

## UVs first
- Seams where nobody looks or where the real thing has a seam: under arms, inside legs, along hard edges, on the back.
- Every hard edge should also be a UV seam when a normal map is baked. A soft edge across a seam is fine.
- Same texel density on all parts of one object: a checker pattern must show squares of one size everywhere. Give faces and hands more on purpose, hidden parts less.
- Texel density = texture size in pixels x UV size / real size in cm. A 2048 map that covers a 200 cm object once gives about 10 pixels per cm, a common value for a character. Hero props seen close need more.
- Space between shells: about 8 pixels at 2048, 16 at 4096. Straight things (belts, planks, pipes) get straight shells.
- Shells may overlap only when they should show the same picture. Never overlap before baking light or ambient occlusion.
- Quick start in Maya: polyAutoProjection for hard surface, polyPlanarProjection or polyCylindricalProjection for simple forms, then sew the needless seams (polyMapSewMove), then lay out (polyMultiLayoutUV). Look at a checker before going on.

## Colour space: the most common mistake
| Map | Colour space |
|---|---|
| base colour, emission colour | sRGB |
| roughness, metalness, normal, height, displacement, occlusion, masks, opacity | Raw |
| HDR image for light | scene-linear of that file, never sRGB |

In Maya: set the file node's colorSpace, and ignoreColorSpaceFileRules to 1 so it stays.

## Connections, Maya Standard Surface or Arnold aiStandardSurface
- base colour: file.outColor to baseColor. Leave the base weight at 1 for exact colours.
- roughness: file.outColorR to specularRoughness, Raw.
- metalness: file.outColorR to metalness, Raw. A real surface is metal or it is not: 0 or 1, in between only for dirt or rust edges.
- normal: file.outColor (Raw) to an aiNormalMap input to normalCamera; without Arnold: file.outAlpha to bump2d.bumpValue, bump2d.bumpInterp = 1 (tangent space), bump2d.outNormal to normalCamera.
- opacity or a mask in the alpha channel: file.outAlpha. For a grey picture without alpha switch on alphaIsLuminance.
- displacement: file.outAlpha to displacementShader.displacement, into the shading group's displacementShader. It needs subdivision at render time.
- Normal map looks inside out: DirectX and OpenGL maps have the green channel turned round. Flip green.
- Several tiles (UDIM): uvTilingMode = 3 and the first tile's file name.

## Values to start from
| Material | Base colour | Metal | Roughness |
|---|---|---|---|
| skin | natural, with redder ears, nose, knuckles | 0 | 0.4 to 0.55, oilier on nose and forehead; subsurface 0.1 to 0.3 |
| cotton | mid, never pure | 0 | 0.8 to 0.95 |
| leather | mid to dark | 0 | 0.45 to 0.7 |
| wood, raw | mid | 0 | 0.6 to 0.85 |
| plastic | any | 0 | 0.25 to 0.5 |
| polished steel | about 0.55 grey | 1 | 0.1 to 0.25 |
| worn iron | about 0.5 grey | 1 | 0.4 to 0.65 |
| gold | 1.0, 0.77, 0.34 | 1 | 0.1 to 0.3 |
| glass | white, transmission 1 | 0 | 0 to 0.05 |

Non-metals stay between about 0.03 (coal) and 0.85 (fresh snow). Pure black or pure white never looks real.

## Making it believable
1. Big colour areas right first, from far away.
2. Roughness variation does more for realism than colour: fingerprints, worn edges, dust in corners.
3. Wear with a reason: edges that rub get brighter, hollows collect dirt, water runs down.
4. No repeats the eye can find. Break a tiling texture with a large soft mask.
5. Judge it under a neutral light and under the shot's light, never in flat viewport light.

## Looks wrong, usual cause
| Looks | Cause |
|---|---|
| metal is black | it has nothing to mirror: put a sky dome or large lights around it before you judge or change the material |
| scratches, wood grain or weave run the wrong way | turn the UV shell: polyEditUV(shell UVs, pivotU, pivotV, angle=90) |
| looks like plastic | the same roughness everywhere |
| pattern far too big or small | texel density differs between the parts |
| texture is black in one place | faces without UVs there |

## Clean before you hand over
No missing files, paths inside the project, right colour space, no unused materials, clear names (sword_blade_mat), square power-of-two sizes for games, one material per part that needs one.

Official pages: Autodesk Maya help, "Shading" and "Color management"; Arnold for Maya user guide, "Standard Surface".
