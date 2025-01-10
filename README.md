# SDGSAT-radiometric-process
Traitements pour la suppression du bruit, la calibration radiométrique et le pansharpening des images SDGSAT

## Suppression du bruit

Application d'un seuil aux bandes PL et PH pour l'image panchromatique et à la RGB convertie en radiance (0.2989 × BandR + 0.5870× BandG + 0.1140 × BandB)
Suppression des pixels isolés

## Calibration radiométrique 

Calibration se fait selon la formule suivante : 𝐿 = DN × Gain + Bias

Avec les valeurs : 

| Band     | Gain         | Bias         |
| -------- | ------------ | ------------ |
| PL       | 0.00008832   | 0.0000167808 |
| PH       | 0.00008757   | 0.0000183897 |
| R        | 0.00001354   | 0.0000136754 |
| G        | 0.00000507   | 0.000006084  |
| B        | 0.0000099253 | 0.0000099253 |

On obtient la radiance apparente : W/m²/sr/μm
Que l'on multiplie par  10^5 pour la convertir en unité : nW\cm²\sr\μm

## Reprojection

Les images sont parfois dans 2 systèmes de projection différents :
-	EPSG : 32632 WGS 84 UTM Zone 32N
-	EPSG : 32631 WGS 84 UTM Zone 31N
Reprojection dans le système de référence français : EPSG 2154 RGF93 Lambert 93

## Fusion

Pour les jours où il faut fusionner plusieurs images pour couvrir l'ensemble du territoire. Les traitements sont réalisés indépendamment sur chaque image puis elles sont assemblées comme par exemple : 

```
gdalbuildvrt -overwrite -resolution user -tr 40 40 -tap -r nearest -srcnodata -9999 -input_file_list buildvrt_RGB.txt tmp.vrt
gdalwarp -dstnodata -9999 -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES tmp.vrt KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A_MERGED_RGB.tif
del tmp.vrt
```
