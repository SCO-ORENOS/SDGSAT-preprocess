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
python preprocessing.py -mn
```

## Étapes

```mermaid
flowchart LR
    A[Crop] --> B
    B[Mask snow*] --> C
    C[Denoise] --> D
    D[Calibration] --> E
    E[Reprojection] --> F
    F[Fusion]
```
(*) : Création d'un masque neige seulement si le produit est listé dans la clé `snow_products` du fichier [config](config.yml).

### Masquage des pixels enneigés (optionnel)
Calcul de masques neige pour les produits listés dans la clé `snow_products` avec comme paramètres les clés `altitude_max`, `altitude_min` et `rge_alti` du fichier config.
* Un pixel est considéré comme enneigé si sa valeur dans la bande rouge est deux fois plus élevée que sa valeur dans la bande verte **et** sa valeur dans la bande bleu.
* De plus, tout les pixels dont l'altitude est supérieure à la valeur de la clé `altitude_max` sont considérés comme enneigé.
* Un pixel dont l'altitude est inférieure à la valeur `altitude_min` n'est pas considéré comme enneigé, même s'il satisfait la première condition.
* Les pixels isolées dans le masque neige sont supprimés.

Remarque : À ce stade du traitement, les pixels enneigés ne sont pas supprimés des images. Toutefois, des masques de neige sont fournis à l'utilisateur pour permettre une exploitation ultérieure.

### Suppression du bruit

- Calcul et application d'un seuil par bande pour les images PAN et RGB selon les paramètres `pan_percentile` et `rgb_percentile` du fichier [config](config.yml).
- Suppression des pixels isolés.

Remarque : les pixels identifiés comme bruit ne sont supprimés de l’image finale que si l’option --mask-noise est activée. Dans tous les cas, les masques de bruit sont générés et fournis à l’utilisateur afin de permettre une utilisation ultérieure. Les seuils utilisés pour chaque bande sont également disponibles dans le fichier `noise_threshold.json` présent dans le dossier `tmp` de chaque image.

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

Reprojection dans le système légal RGF93 Lambert 93 (EPSG:2154)

### Fusion
L'algorithme permet également de fusionner les images prétraitées ainsi que les masques de neige, à l'intérieur des limites définies par la clé `region_of_interest` du fichier [config](config.yml).
Les images sont fusionnées uniquement lorsqu’elles partagent la même date d’acquisition.

### Dossier résultat
Le dossier résultat présente l'arborescence suivante:

```
resultats/
├── produit_XX/
    ├── tmp/
        ├── XX_PAN_CALIB.tif
        ├── XX_PAN_CROP.tif
        ├── XX_PXS.tif
        ├── XX_RGB_CALIB.tif
        ├── XX_RGB_CROP.tif
        ├── PAN_NOISE_MASK.tif
        ├── PAN_SNOW_MASK
        ├── RGB_NOISE_MASK.tif
        ├── RGB_SNOW_MASK.tif
        └── RGEALTI_2_5M_CROP.tif
    ├── XX_PAN_CALIB_REPROJ.tif
    ├── XX_PXS_CALIB_REPROJ.tif
    └── XX_RGB_CALIB_REPROJ.tif

├── produit_YY/
.
```
Chaque produit prétraités comprend sont propre dossier avec les images prétraitées (RGB, PAN, PXS) à la racine et un dossier temporaire comprenant notamment les masques bruit et neige pour chaque image.
