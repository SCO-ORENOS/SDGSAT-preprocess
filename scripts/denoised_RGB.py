#!/usr/bin/env python3
import sys 
import numpy as np
from scipy.signal import convolve2d
import rasterio

GRAYSCALE_COEFFS = (0.2989, 0.587, 0.114)
dtype = np.float32

def load_image(image_path):
    """
    Load an image from a file and optionally apply a mask to it.

    :param image_path: Path to the image file.
    :return: Tuple of (image array, image transform, crs).
    """
    with rasterio.open(image_path) as dataset:
        image = dataset.read()
        image_transform = dataset.transform
        crs = dataset.crs
        profile = dataset.profile
    return image, image_transform, crs, profile

def save_image(image, output_path, transform, crs, count):
    """
    Save an image to a file.

    :param image: Image array to be saved.
    :param output_path: Path to save the image.
    :param transform: Affine transformation of the image.
    :param crs: Coordinate reference system of the image.
    :param count: Number of bands in the image.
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
        compress='lzw'
    ) as dst:
        if count == 1:
            dst.write(image, 1)
        else:
            dst.write(image)


def rgb_rad_to_grays(image: np.ndarray, profile: dict, nodata: float = None, coeffs: tuple = GRAYSCALE_COEFFS): # type: ignore
    """
    Compute RGB to grayscale radiance using coefficients to weight channels.

    :param image: RGB image array
    :param profile: Image profile dictionary
    :param nodata: No-data value
    :param coeffs: Coefficients for RGB to grayscale conversion
    :return: Grayscale image array
    """
    coeffs = np.array(coeffs, dtype=np.float32) # type: ignore
    image, nodata, mask = manage_nodata(image, profile, nodata)
    if image.dtype != np.float32:
        image = image.astype(np.float32)
    image = np.multiply(np.expand_dims(coeffs, (1, 2)), image, out=image)
    image = image.sum(axis=0, out=image[0])
    return image

def manage_nodata(img: np.ndarray, meta: dict, nodata: float = None) -> tuple: # type: ignore
    """
    Manage no-data values in the image.

    :param img: Image array
    :param meta: Image metadata dictionary
    :param nodata: No-data value
    :return: Tuple containing the processed image, no-data value, and mask
    """
    img_nodata = meta.get("nodata")
    if nodata is None:
        nodata = img_nodata
    else:
        user_nodata = nodata
        if img_nodata is not None and img_nodata != user_nodata:
            img = np.where(img == img_nodata, user_nodata, img)
            nodata = user_nodata
    if nodata is None:
        return img, None, None
    if np.isnan(np.sum(img)):
        img = np.where(np.isnan(img), nodata, img)
    mask = ~((img == nodata).sum(axis=0, dtype=np.ubyte) == 3)
    return img, nodata, mask

def remove_dark_current_noise(image, threshold_rad):
    """
    Suppression du bruit basé sur un seuil.

    :param image: Input image array.
    :param threshold_rad: Threshold value.
    :return: Cleaned image array.
    """
    cleaned_image = np.where(image > threshold_rad, 1, 0)
    return cleaned_image

def remove_isolated_noise(binary_image, threshold_neighbors=1): 
    """
    Removes isolated pixels based on neighbor counts using convolution.
    
    :param binary_image: Input binary image (2D numpy array).
    :param threshold_neighbors: Minimum number of neighbors to retain a pixel.
    :return: Processed binary image.
    """
    kernel = np.ones((3, 3), dtype=int)  # 3x3 neighborhood
    kernel[1, 1] = 0  # Exclude the center pixel
    neighbor_count = convolve2d(binary_image, kernel, mode="same", boundary="fill", fillvalue=0)
    filtered_image = np.where((binary_image == 1) & (neighbor_count >= threshold_neighbors), 1, 0)
    return filtered_image
    
def rgb_cleaned_image(rgb_image, binary_image):
    """
    Clean an RGB image using a binary mask.

    :param rgb_image: Input RGB image array.
    :param binary_image: Binary mask array.
    :return: Cleaned RGB image array.
    """
    final_rgb = np.zeros_like(rgb_image)
    for i in range (3):
        final_rgb[i] = np.where(binary_image > 0, rgb_image[i], 1)
    return final_rgb

def denoise_sdg_sat_images_with_radiance(threshold_rad, rgb_path, output_path):
    """
    Denoise SDGSAT images by applying a series of image processing steps based on the radiance.

    :param rgb_path: Path to the input RGB image file 
    :param output_path: Path to save the outputs (cleaned RGB image and others)
    :param threshold_rad: Threshold value for binarization of the RGB image
    """
    rgb_image, transform, crs, profile = load_image(rgb_path)
    rad_tot = rgb_rad_to_grays(rgb_image, profile)
    cleaned_image = remove_dark_current_noise(rad_tot, threshold_rad)
    binary_rad_cleaned = remove_isolated_noise(cleaned_image)

    # Extract the light information of the RGB bands and remove the noise in the dark areas 
    final_rgb = rgb_cleaned_image(rgb_image, binary_rad_cleaned)

    save_image(final_rgb, output_path,  transform, crs, 3)
    

if __name__ == "__main__":
    denoise_sdg_sat_images_with_radiance(
        threshold_rad=5, 
        rgb_path = sys.argv[1], 
        output_path = sys.argv[2]
    )
