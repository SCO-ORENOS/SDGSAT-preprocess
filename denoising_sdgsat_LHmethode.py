#!/usr/bin/env python3
import sys
from pathlib import Path  
import numpy as np
import cv2
import rasterio
from rasterio import mask
from scipy.ndimage import convolve
from skimage.morphology import footprint_rectangle, dilation
from skimage.measure import block_reduce
import geopandas as gpd
import matplotlib.pyplot as plt

DARK_DN = 1        # seuil du residual dark noise, , article = 3
S = 1              # pixels voisins, article = 3
M = 1              # buffer 8-voisinage, article = 1
GRID_SIZE = 4      # grille de fusion, article = 4*4

def load_image(image_path, ze):
    """
    Load an image, optionally apply a mask to it.
    """
    with rasterio.open(image_path) as dataset:
        if ze is not None:
            ze = ze.to_crs(dataset.crs)
            image, image_transform = mask.mask(dataset, ze.geometry, crop=True)
        else:
            image = dataset.read()
            image_transform = dataset.transform
        crs = dataset.crs
    return image, image_transform, crs

def save_image(image, output_path, transform, crs, count):
    with rasterio.open(
        output_path,
        'w',
        driver='GTiff',
        height=image.shape[1] if count > 1 else image.shape[0],
        width=image.shape[2] if count > 1 else image.shape[1],
        count=count,
        dtype=image.dtype,
        crs=crs,
        transform=transform,
        compress='lzw'
    ) as dst:
        if count == 1:
            dst.write(image, 1)
        else:
            dst.write(image)

def remove_dark_current(binary_image, image, DARK_DN):
    """
    Suppression du bruit basé sur un seuil.
    """
    binary_image[image <= DARK_DN] = 0
    return binary_image

def binarize_image(image):
    """
    Création de l'image binaire.
    """
    #DB = np.percentile(image, 0.1)
    DB = image.min()
    return (image > DB).astype(np.uint8)

"""
def remove_isolated_noise(binary_image, threshold_neighbors=1): 
    
    #Remove isolated noise from a binary image.
    
    num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(binary_image.astype(np.uint8), connectivity=8) 
    # Boucle qui va dans chaque élément et les supprime si moins ou équivalent au seuil défini 
    for label in range(1, num_labels):  # Commence à 1 pour ignorer le background
        if stats[label, cv2.CC_STAT_AREA] <= threshold_neighbors:    # CC_STAT_AREA: The total area (in pixels) of the connected component.
            binary_image[labels == label] = 0
    return binary_image
"""

def remove_isolated_noise_neighbors(binary_image, S):
    """
    Remove isolated noise using exact 8-neighbourhood pixel counting
    (strict implementation of the SDGSAT-1 article)
    S : Minimum number of neighboring pixels required
    """
    # 8-neighbourhood kernel (center excluded)
    kernel = np.array([
        [1, 1, 1],
        [1, 0, 1],
        [1, 1, 1]
    ], dtype=np.uint8)

    # Count neighbors for each pixel
    neighbor_count = convolve(binary_image, kernel, mode="constant", cval=0)

    # Remove isolated pixels
    cleaned = binary_image.copy()
    cleaned[(binary_image == 1) & (neighbor_count < S)] = 0
    return cleaned

def intersect_pl_ph(pl_bin, ph_bin):
    """
    Intersect two binary images.
    """
    return np.logical_and(pl_bin, ph_bin).astype(np.uint8)

def buffer_regions(binary_image, M):
    """
    Buffer regions in a binary image.
    """
    footprint = footprint_rectangle((3, 3))  # 8-neighbourhood
    buffered = binary_image.copy()
    for _ in range(M):
        buffered = dilation(buffered, footprint)
    return buffered

def extract_lighting_areas(pl_image, ph_image):
    """
    Extract lighting areas by intersecting two images.
    """
    lighting_area = np.logical_and(pl_image, ph_image).astype(np.uint8)
    valid_lighting_area = buffer_regions(lighting_area, M)
    return valid_lighting_area

def grid_merge(binary_image, grid_size=4):
    """
    Divide the panchromatic band into a grid of 4 x 4-pixel dimensions and merge the pixels within the grid into one pixel, 
    setting the merged pixel value to 1 for a light grid, if the sum of all pixels values in the grid is greater than 0, 
    otherwise, set it to 0 for a dark grid
    """
    return block_reduce(binary_image, block_size=(grid_size, grid_size), func=np.max) # type: ignore

def expand_image(merged_image, factor, original_shape):
    """
    Expand a smaller binary image to a larger size to obtain a light region for extracting lighting information in the RGB bands
    """
    expanded_image = np.kron(merged_image, np.ones((factor, factor)))
    # Faire concorder les shape original 
    if expanded_image.shape != original_shape:
        expanded_image = expanded_image[:original_shape[0], :original_shape[1]]
    return expanded_image

def extract_light_information(mask, panchro):
    """
    Extract light information from a panchromatic image using a mask.
    """
    final_panchro = np.where(mask, panchro, 0)
    return final_panchro

def rgb_cleaned_image(rgb_image, binary_final_hdr):
    """
    Clean an RGB image using a binary mask.
    """
    final_rgb = np.zeros_like(rgb_image)
    for i in range (3):
        final_rgb[i] = np.where(binary_final_hdr > 0, rgb_image[i], 0)
    return final_rgb

def plot_hdr_histogram(hdr_original, hdr_clean, bins=256):
    """
    Le pic principal doit rester au même endroit
    La queue basse (bruit sombre) doit disparaître
    Un déplacement global du pic = perte radiométrique
    """
    # Masques valides (évite les zéros)
    orig_vals = hdr_original[hdr_original > 0]
    clean_vals = hdr_clean[hdr_clean > 0]

    vmin = min(orig_vals.min(), clean_vals.min())
    vmax = max(orig_vals.max(), clean_vals.max())

    plt.figure(figsize=(8, 5))
    plt.hist(orig_vals, bins=bins, range=(vmin, vmax),
             alpha=0.5, label="HDR original", density=True)
    plt.hist(clean_vals, bins=bins, range=(vmin, vmax),
             alpha=0.5, label="HDR nettoyé", density=True)

    plt.xlabel("DN (HDR)")
    plt.ylabel("Densité (log)")
    plt.yscale("log")
    plt.title("Histogramme HDR – Avant / Après nettoyage")
    plt.legend()
    plt.grid(True, alpha=0.3)
    plt.show()

def plot_hdr_cdf(hdr_original, hdr_clean):
    """Courbes cumulées des deux images HDR"""
    orig_vals = np.sort(hdr_original[hdr_original > 0])
    clean_vals = np.sort(hdr_clean[hdr_clean > 0])

    cdf_orig = np.arange(len(orig_vals)) / len(orig_vals)
    cdf_clean = np.arange(len(clean_vals)) / len(clean_vals)

    plt.figure(figsize=(7, 5))
    plt.plot(orig_vals, cdf_orig, label="HDR original")
    plt.plot(clean_vals, cdf_clean, label="HDR nettoyé")

    plt.xlabel("DN (HDR)")
    plt.ylabel("CDF")
    plt.title("HDR – Fonction de distribution cumulée")
    plt.legend()
    plt.grid(True)
    plt.show()

def plot_rgb_histograms(rgb_original, rgb_clean, bins=256):
    bands = ["Red", "Green", "Blue"]
    colors = ["red", "green", "blue"]

    fig, axes = plt.subplots(1, 3, figsize=(15, 4), sharey=True)

    for i in range(3):
        orig_vals = rgb_original[i][rgb_original[i] > 0]
        clean_vals = rgb_clean[i][rgb_clean[i] > 0]

        vmin = min(orig_vals.min(), clean_vals.min())
        vmax = max(orig_vals.max(), clean_vals.max())

        axes[i].hist(orig_vals, bins=bins, range=(vmin, vmax),
                     alpha=0.5, density=True, color=colors[i],
                     label="Original")
        axes[i].hist(clean_vals, bins=bins, range=(vmin, vmax),
                     alpha=0.5, density=True, histtype="step",
                     linewidth=2, color="black",
                     label="Nettoyé")

        axes[i].set_title(bands[i])
        axes[i].set_xlabel("DN")
        axes[i].grid(True, alpha=0.3)

    axes[0].set_ylabel("Densité")
    axes[0].legend()
    plt.yscale("log")
    plt.suptitle("Histogrammes RGB – Avant / Après nettoyage")
    plt.tight_layout()
    plt.show()

def denoise_sdg_sat_images_with_panchro(panchro_path, rgb_path, output_directory, ze_path=None):
    """
    Denoise SDGSAT images by applying a series of image processing steps based on the panchromatic image.
    """
    ze = gpd.read_file(ze_path) if ze_path else None
    lh, pan_transform, pan_crs = load_image(panchro_path, ze)
    rgb, rgb_transform, rgb_crs = load_image(rgb_path, ze)

    pl = lh[0].astype(np.float32)
    ph = lh[1].astype(np.float32)
    hdr = lh[2].astype(np.float32)

    # Binarisation et nettoyage des images panchro
    pl_bin = binarize_image(pl)
    ph_bin = binarize_image(ph)
    pl_bin = remove_dark_current(pl_bin, pl, DARK_DN)
    ph_bin = remove_dark_current(ph_bin, ph, DARK_DN)

    # Supprime les pixels isolés
    pl_bin = remove_isolated_noise_neighbors(pl_bin, S)
    ph_bin = remove_isolated_noise_neighbors(ph_bin, S)

    # Surface éclairée commune entre les deux bandes panchro
    lighting_area = intersect_pl_ph(pl_bin, ph_bin)

    # Buffer les régions éclairées
    DE = buffer_regions(lighting_area, M)
    hdr_clean = np.where(DE, hdr, 0)
    pl_clean = np.where(DE, pl, 0)
    ph_clean = np.where(DE, ph, 0)
    pan_binary = ((pl_clean + ph_clean) > 0).astype(np.uint8)

    # Divise l'image panchro en grilles (4*4)et fusionne les pixels
    merged = block_reduce(pan_binary, (GRID_SIZE, GRID_SIZE), np.max)
    expanded = expand_image(merged, GRID_SIZE, pan_binary.shape)

    # Resize PAN => RGB
    expanded_rgb = cv2.resize(
        expanded,
        (rgb.shape[2], rgb.shape[1]),
        interpolation=cv2.INTER_NEAREST
    )

    # Extrait l'information lumineuse des bandes RGB
    final_rgb = rgb_cleaned_image(rgb, expanded_rgb)

    out = Path(output_directory) / Path(panchro_path).stem[:17]
    out.mkdir(parents=True, exist_ok=True)

    save_image(final_rgb, out / "RGB_denoised.tif", rgb_transform, rgb_crs, 3)
    save_image(hdr_clean, out / "HDR__denoised.tif", pan_transform, pan_crs, 1)
    save_image(expanded_rgb, out / "RGB_mask.tif", rgb_transform, rgb_crs, 1)

    plot_hdr_histogram(hdr, hdr_clean)
    #plot_hdr_cdf(hdr, hdr_clean)
    plot_rgb_histograms(rgb, final_rgb)


denoise_sdg_sat_images_with_panchro(
        #panchro_path="D:/PROJETS/SCO_ORENOS/IMAGES/KX10_GIU_20231006_E5.97_N44.97_202300407305_L4A/KX10_GIU_20231006_E5.97_N44.97_202300407305_L4A_B_LH.tif",
        #rgb_path="D:/PROJETS/SCO_ORENOS/IMAGES/KX10_GIU_20231006_E5.97_N44.97_202300407305_L4A/KX10_GIU_20231006_E5.97_N44.97_202300407305_L4A_B_RGB.tif",
        panchro_path="D:/PROJETS/SCO_ORENOS/IMAGES/KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A/KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A_B_LH.tif",
        rgb_path="D:/PROJETS/SCO_ORENOS/IMAGES/KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A/KX10_GIU_20241215_E5.90_N46.99_202400134335_L4A_B_RGB.tif",
        output_directory='D:/PROJETS/SCO_ORENOS/IMAGES',
        #ze_path="D:/PROJETS/SCO_ORENOS/DATA/ze/dept_haute_savoie_tampon_1km.shp"
    )

"""
if __name__ == "__main__":
    denoise_sdg_sat_images_with_panchro(
        panchro_path=sys.argv[1],
        rgb_path=sys.argv[2],
        output_directory=sys.argv[3],
        ze_path=sys.argv[4] if len(sys.argv) > 4 else None
    )
"""

