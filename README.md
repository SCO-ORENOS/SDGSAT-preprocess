# SDGSAT-1 preprocessing script

Script GDAL et Numpy pour le pré-traitement des images de nuit SDGSAT-1

## Utilisation

```sh
git clone https://github.com/SCO-ORENOS/SDGSAT-preprocess.git
cd SDGSAT-preprocess

# Modifier environment.yml si besoin de changer le nom de l'env
conda env create -f environment.yml
conda activate orenos

# Modifier config.yml avant de lancer le script
python preprocessing.py
```

## Étapes

```mermaid
flowchart LR
    A[Crop] --> B
    B[Denoise] --> C
    C[Calibration] --> D
    D[Pansharpening] --> E
    E[Reprojection]
```

### Suppression du bruit

- Application d'un seuil aux bandes PL et PH pour l'image panchromatique
- Application d'un seuil sur RGB convertie en nuance de gris (0.2989 × B + 0.5870 × G + 0.1140 × R)
- Suppression des pixels isolés

### Calibration radiométrique

Calibration se fait selon la formule suivante : 𝐿 = DN × Gain + Bias

Avec les valeurs (mise à jour Février 2025) :

| Band | Gain         | Bias         |
| ---- | ------------ | ------------ |
| R    | 0.0000102744 | 0.0000099253 |
| G    | 0.0000041779 | 0.0000060840 |
| B    | 0.0000070119 | 0.0000136754 |
| PL   | 0.0000674154 | 0.0000167808 |
| PH   | 0.0000643698 | 0.0000183897 |

On obtient la radiance apparente : W/m²/sr/μm
Que l'on multiplie par 10^5 pour la convertir en unité : nW/cm²/sr/μm

N.B. la bande rouge est exceptionnellement large pour ce capteur  
![Spectral response](https://ars.els-cdn.com/content/image/1-s2.0-S156984322400102X-gr3.jpg)

Source : <https://doi.org/10.1016/j.jag.2024.103748>.

### Reprojection

Les images sont parfois dans 2 systèmes de projection différents :

- EPSG : 32632 WGS 84 UTM Zone 32N
- EPSG : 32631 WGS 84 UTM Zone 31N

Reprojection dans le système légal EPSG 2154 RGF93 Lambert 93

### Fusion

Dans le cas où il faut fusionner deux tuiles afin de couvrir l'ensemble du territoire.  
Les traitements sont réalisés indépendamment sur chaque image avant de les assembler grâce à un VRT :

```sh
basename="KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A"
gdalbuildvrt -overwrite tmp.vrt "$basename"_A_PAN_CALIB_REPROJ.tif "$basename"_B_PAN_CALIB_REPROJ.tif
gdalwarp -dstnodata -9999 -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES tmp.vrt "$basename"_MERGED_PAN.tif
```
