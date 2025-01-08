#!/usr/bin/env python3
import sys
import numpy as np
from scipy.signal import convolve2d
import rasterio

def load_image(image_path):
    """
    Load an image from a file and optionally apply a mask to it.

    :param image_path: Path to the image file.
    :return: Tuple of (image array, image transform, crs, nodata value).
    """
    with rasterio.open(image_path) as dataset:
        image = dataset.read()
        image_transform = dataset.transform
        crs = dataset.crs
        nodata = dataset.nodata  # Get NoData value
    return image, image_transform, crs, nodata

def save_image(image, output_path, transform, crs, count, nodata):
    """
    Save an image to a file.

    :param image: Image array to be saved.
    :param output_path: Path to save the image.
    :param transform: Affine transformation of the image.
    :param crs: Coordinate reference system of the image.
    :param count: Number of bands in the image.
    :param nodata: NoData value to set in the output.
    """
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
        nodata=nodata,  # Set NoData value
        compress='lzw'
    ) as dst:
        if count == 1:
            dst.write(image, 1)
        else:
            dst.write(image)

def remove_dark_current_noise(image, threshold_rad, valid_pixels):
    """
    Suppression du bruit basé sur un seuil.

    :param image: Input image array.
    :param threshold_rad: Threshold value.
    :param valid_pixels: exclude nodata value.
    :return: Cleaned image array.
    """
    cleaned_image = np.where((image > threshold_rad) & valid_pixels, 1, 0)
    #cleaned_image = np.where(image > threshold_rad, 1, 0)
    return cleaned_image

def remove_isolated_noise(binary_image, nodata, valid_pixels, threshold_neighbors=1): 
    """
    Removes isolated pixels based on neighbor counts using convolution.
    
    :param binary_image: Input binary image (2D numpy array).
    :param valid_pixels: exclude nodata value.
    :param nodata: nodata value from the PAN image
    :param threshold_neighbors: Minimum number of neighbors to retain a pixel.
    :return: Processed binary image.
    """
    kernel = np.ones((3, 3), dtype=int)  # 3x3 neighborhood
    kernel[1, 1] = 0  # Exclude the center pixel
    neighbor_count = convolve2d(binary_image, kernel, mode="same", boundary="fill", fillvalue=0)
    filtered_image = np.where((binary_image == 1) & (neighbor_count >= threshold_neighbors), 1, 0)
    filtered_image[~valid_pixels] = nodata
    return filtered_image

def denoise_sdg_sat_images_with_panchro(panchro_threshold, panchro_path, output_path, output_path_mask):
    """
    Denoise SDGSAT images by applying a series of image processing steps based on the panchromatic image.

    :param panchro_threshold: Threshold value for binarization of the panchro image
    :param panchro_path: Path to the input Panchro image file
    :param output_path: Path to save the output denoised image
    :param output_path_mask: Path to save the output mask
    """
    panchro_image, transform, crs, nodata  = load_image(panchro_path)

    final_pan = np.zeros_like(panchro_image)
    for i in range(2): 
        band = panchro_image[i]
        valid_pixels = (band != nodata)
        cleaned_pan = remove_dark_current_noise(band, panchro_threshold, valid_pixels)
        cleaned_binary_pan = remove_isolated_noise(cleaned_pan, nodata, valid_pixels)
        final_pan[i] = np.where(cleaned_binary_pan > 0, band, 1)
    
    # Reapply nodata to ensure consistency
    final_pan[panchro_image == nodata] = nodata
    save_image(final_pan, output_path,  transform, crs, 3, nodata)
    cleaned_binary_pan[~valid_pixels] = nodata
    save_image(cleaned_binary_pan, output_path_mask, transform, crs, 1, nodata)


if __name__ == "__main__":
    denoise_sdg_sat_images_with_panchro(
        panchro_threshold=4, 
        panchro_path=sys.argv[1],
        output_path=sys.argv[2],
        output_path_mask=sys.argv[3],
    )
