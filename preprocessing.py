#!/usr/bin/env python3
############################################################################
# SDGSAT-1 Preprocessing: crop -> denoise -> calib -> pansharp -> reproj
#
# Authors: Tom Brunelle, Vincent Delbar / La TeleScop
# Date: 2025-02-26
# License: GPLv3
# Version: 0.3
#
# Usage: python preprocessing.py [--config-file FILEPATH] [--delete-tmp]
############################################################################

import argparse
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import scipy
import yaml
from osgeo import gdal, ogr, osr
from osgeo_utils.gdal_pansharpen import gdal_pansharpen
from tqdm import tqdm

gdal.UseExceptions()
#os.environ["CPL_DEBUG"] = "ON"
os.environ["CPL_LOG"] = "GDAL_CPL.log"

DEFAULT_CONFIG = Path(__file__).parent / "config.yml"

# For RGB to grayscale transform
RGB_WEIGHTS = (0.2989, 0.587, 0.114)
# Value to filter noise
RGB_THRESHOLD = 5  # after grayscale conversion
PAN_THRESHOLD = 4

# Calibration values = {Band : (Gain, Bias)}
CALIB_RGB = {
    1: (0.0000102744, 0.0000099253),  # R
    2: (0.0000041779, 0.0000060840),  # G
    3: (0.0000070119, 0.0000136754),  # B
}
CALIB_PAN = {
    1: (0.0000674154, 0.0000167808),  # PL
    2: (0.0000643698, 0.0000183897),  # PH
}  # Last update: 2025-02-25

# Settings to warp final images
NODATA = 0
SRS = "EPSG:2154"
RESAMPLING_ALG = "near"

COMPRESS = ["COMPRESS=LZW", "PREDICTOR=2"]
COMPRESS_STR = " ".join([f"-co {option}" for option in COMPRESS])


def compute_stats(image: Path):
    """Function to replace gdal_edit.py -stats"""
    ds = gdal.Open(str(image), gdal.GA_Update)
    for i in range(ds.RasterCount):
        ds.GetRasterBand(i + 1).ComputeStatistics(approx_ok=False)
    ds = None


def build_overviews(image: Path, levels: list[int], alg: str = "average"):
    """Function to replace gdaladdo"""
    ds = gdal.Open(str(image), gdal.GA_ReadOnly)
    gdal.SetConfigOption("COMPRESS_OVERVIEW", "LZW")
    gdal.SetConfigOption("PREDICTOR_OVERVIEW", "2")
    ds.BuildOverviews(alg.upper(), levels)
    ds = None


def get_projwin_intersection(vector: Path, raster: Path) -> list[float]:
    """Compute projwin from intersection of vector extent and raster extent"""

    # Open raster and get GeoTransform
    raster_ds = gdal.Open(raster, gdal.GA_ReadOnly)
    gt = raster_ds.GetGeoTransform()
    xsize, ysize = raster_ds.RasterXSize, raster_ds.RasterYSize
    spatial_ref = osr.SpatialReference()
    spatial_ref.ImportFromWkt(raster_ds.GetProjection())
    raster_ds = None
    # Reproject ROI layer to image SRS in order to get correct BBOX
    epsg = spatial_ref.GetAttrValue("AUTHORITY", 1)
    # Use ogr2ogr because it's a lot simpler than using OGR python API
    command = f'ogr2ogr -t_srs "EPSG:{epsg}" roi_{epsg}.gpkg {vector}'
    subprocess.run(command, shell=True, check=True)

    # Open vector and get extent
    vector_ds = ogr.Open(f"roi_{epsg}.gpkg")
    vector_layer = vector_ds.GetLayer()
    vector_extent = vector_layer.GetExtent()  # (minX, maxX, minY, maxY)
    vector_ds = None

    # Compute raster extent
    raster_min_x = gt[0]
    raster_max_y = gt[3]
    raster_max_x = gt[0] + gt[1] * xsize
    raster_min_y = gt[3] + gt[5] * ysize  # gt[5] is negative

    # Compute intersection (ensure correct min/max order)
    ulx = max(raster_min_x, vector_extent[0])  # Upper Left X
    uly = min(raster_max_y, vector_extent[3])  # Upper Left Y
    lrx = min(raster_max_x, vector_extent[1])  # Lower Right X
    lry = max(raster_min_y, vector_extent[2])  # Lower Right Y

    # Ensure valid intersection
    if ulx >= lrx or lry >= uly:
        raise ValueError("No valid intersection between raster and vector extents!")

    return [ulx, uly, lrx, lry]


def crop(rgb: Path, pan: Path, shape: Path, image_label: str) -> tuple[Path]:
    """Crop RGB and PAN images to vector layer extent using GDAL Translate"""

    # print(f"GDAL Translate crop image {rgb}")
    projwin = get_projwin_intersection(shape, pan)
    out_rgb = Path(f"{image_label}_RGB_CROPPED.tif")
    options = COMPRESS + ["PHOTOMETRIC=RGB"]
    gdal.Translate(out_rgb, rgb, projWin=projwin, creationOptions=options)
    # print(f"GDAL Translate crop image {pan}")
    out_pan = Path(f"{image_label}_PAN_CROPPED.tif")
    gdal.Translate(out_pan, pan, projWin=projwin, creationOptions=COMPRESS)

    return out_rgb, out_pan


def remove_isolated_pixels(bin_image: np.ndarray, max_neighbors: int = 1) -> np.ndarray:
    """Removes isolated pixels based on neighbor counts using convolution"""

    kernel = np.ones((3, 3), dtype=int)  # 3x3 neighborhood
    kernel[1, 1] = 0  # Exclude the center pixel
    count_neighbors = scipy.signal.convolve2d(bin_image, kernel, mode="same")
    mask = np.where((bin_image == 1) & (count_neighbors >= max_neighbors), 1, 0)
    return mask


def rgb_denoise(rgb: np.ndarray, threshold: int = RGB_THRESHOLD) -> tuple[np.ndarray]:
    """Denoise RGB, transform to grayscale, apply threshold, remove isolated pixels"""

    # Check where all bands are nodata (SDGSAT nodata is 0)
    nodata_mask = (rgb.sum(axis=0) == 0).astype(bool)
    # Compute grayscale aka brightness
    weights = np.array(RGB_WEIGHTS, dtype=np.float32)
    weights = np.expand_dims(weights, (1, 2))
    grayscale = np.multiply(weights, rgb).sum(axis=0)
    # Mask
    valid_pixels = np.where((grayscale > threshold) & ~nodata_mask, 1, 0)
    valid_pixels = remove_isolated_pixels(valid_pixels)
    # Set to one outside of valid pixel mask
    rgb = np.where(valid_pixels, rgb, 1)

    return rgb, nodata_mask


def pan_denoise(pan: np.ndarray, threshold: int = PAN_THRESHOLD) -> tuple[np.ndarray]:
    """Denoising PAN: apply threshold to both bands LH / PH, remove isolated pixels"""

    # Check where all bands are nodata (SDGSAT nodata is 0)
    nodata_mask = (pan.sum(axis=0) == 0).astype(bool)
    for i in range(2):
        valid_pixels = np.where((pan[i] > threshold) & ~nodata_mask, 1, 0)
        valid_pixels = remove_isolated_pixels(valid_pixels)
        # Set to one outside of valid pixels mask
        pan[i] = np.where(valid_pixels, pan[i], 1)

    return pan, nodata_mask


def denoise_and_calibrate(rgb: Path, pan: Path, image_label: str) -> tuple[Path]:
    """
    Calibration of the RGB and PAN images with Numpy
    Using the following formula : L = DN * Gain + Bias
    Force a value of 1 for black (image background) and 0 for nodata
    Multiply by 10^5 to transform radiance from W/m2/sr/μm to nW/cm/sr/μm
    """

    dtype = gdal.GDT_Float32
    driver = gdal.GetDriverByName("GTiff")

    # print(f"Numpy denoise and compute absolute band calibration of image {rgb}")
    ds_rgb = gdal.Open(str(rgb), gdal.GA_ReadOnly)
    nbands = ds_rgb.RasterCount
    assert nbands == len(CALIB_RGB), "RGB band count does not match calib values dict"

    # Prepare output RGB dataset
    out_rgb = Path(f"{image_label}_RGB_CALIBRATED.tif")
    cols, rows = ds_rgb.RasterXSize, ds_rgb.RasterYSize
    options = COMPRESS + ["PHOTOMETRIC=RGB"]
    out_ds_rgb = driver.Create(str(out_rgb), cols, rows, nbands, dtype, options=options)
    out_ds_rgb.SetGeoTransform(ds_rgb.GetGeoTransform())
    out_ds_rgb.SetProjection(ds_rgb.GetProjection())

    # Compute and write each calibrated band one by one
    data = ds_rgb.ReadAsArray().astype(np.float32)
    # Always close GDAL datasets !
    ds_rgb = None
    data, nodata_mask = rgb_denoise(data)
    for bn, (gain, bias) in CALIB_RGB.items():
        # Numpy array index starts at 0, and gdal band index starts at 1
        array = np.where(data[bn - 1] > 1, (data[bn - 1] * gain + bias) * 1e5, 1)
        # Force 1 as min band value, since 0 is reserved for nodata
        array = np.where(array < 1, 1, array)
        # Reset pixels to 0 outside of image extent
        array = np.where(nodata_mask, NODATA, array)
        out_band = out_ds_rgb.GetRasterBand(bn)
        out_band.WriteArray(array)
        out_band.SetNoDataValue(NODATA)
    out_ds_rgb = None

    # print(f"Numpy denoise compute absolute band calibration of image {pan}")
    ds_pan = gdal.Open(str(pan), gdal.GA_ReadOnly)
    cols, rows = ds_pan.RasterXSize, ds_pan.RasterYSize
    # Prepare output PAN dataset
    out_pan = Path(f"{image_label}_PAN_CALIBRATED.tif")
    out_ds_pan = driver.Create(str(out_pan), cols, rows, 1, dtype, options=COMPRESS)
    out_ds_pan.SetGeoTransform(ds_pan.GetGeoTransform())
    out_ds_pan.SetProjection(ds_pan.GetProjection())

    # Read data
    data = ds_pan.ReadAsArray().astype(np.float32)
    ds_pan = None
    data = np.delete(data, 2, axis=0)  # drop "HDR" band
    data, nodata_mask = pan_denoise(data)
    # For PAN compute mean of calibrated PL and PH bands
    for bn, (gain, bias) in CALIB_PAN.items():
        array = np.where(data[bn - 1] > 1, (data[bn - 1] * gain + bias) * 1e5, 1)
        data[bn - 1] = np.where(nodata_mask, NODATA, array)
    arr_mean = np.mean(data, axis=0)
    out_ds_pan.GetRasterBand(1).WriteArray(arr_mean)
    out_ds_pan.GetRasterBand(1).SetNoDataValue(NODATA)
    out_ds_pan = None

    return out_rgb, out_pan


def pansharpen(rgb: Path, pan: Path, image_label: str) -> Path:
    """Performs pansharpening using GDAL script (currently unavailable in GDAL python API)"""

    pansharp_output = Path(f"{image_label}_PXS.tif")
    gdal_pansharpen(
        pan_name=str(pan),
        spectral_names=[str(rgb)],
        dst_filename=pansharp_output,
        resampling="bilinear",
        spat_adjust="intersection",
        num_threads="ALL_CPUS",
        nodata_value=NODATA,
        creation_options=COMPRESS + ["PHOTOMETRIC=RGB"],
        progress_callback=None
    )
    compute_stats(pansharp_output)

    return pansharp_output


def reproject(image: Path, out_dir: Path, cutline: Path, res: int) -> Path:
    """Reprojection with forced target resolution and clip / crop to cutline"""

    # print(f"GDAL Warp reproject image {image}")
    out_file = out_dir / (image.stem + "_REPROJECTED.tif")
    is_pxs = image.stem.endswith("_PXS")
    gdal.WarpOptions()
    gdal.Warp(
        str(out_file),
        str(image),
        format="GTiff",
        outputType=gdal.GDT_UInt16,
        dstAlpha=is_pxs,
        dstNodata=None if is_pxs else NODATA,
        dstSRS=SRS,
        xRes=res,
        yRes=res,
        targetAlignedPixels=True,
        resampleAlg=RESAMPLING_ALG,
        cutlineDSName=str(cutline),
        cropToCutline=True,
        multithread=True,
        creationOptions=COMPRESS,
    )
    compute_stats(out_file)
    if is_pxs:
        build_overviews(out_file, [2, 4, 8, 16])

    return out_file


def read_config(config_file: str):
    """Load configuration and raises errors if needed"""

    with open(config_file, "r") as f:
        config = yaml.safe_load(f)

    try:
        project_dir = Path(config["project_dir"])
        roi = Path(config["region_of_interest"])
        images_dir = Path(config["images_dir"])
    except TypeError as e:
        raise ValueError(f"Missing or malformed config in {config_file}") from e

    project_dir.mkdir(parents=True, exist_ok=True)
    if not images_dir.exists():
        raise FileNotFoundError("Missing images directory")
    if not roi.exists():
        raise FileNotFoundError(f"Missing vector layer {roi}")
    image_labels = config["products"]
    if not image_labels:
        raise ValueError("Missing images to process in config file")

    return project_dir, roi, images_dir, image_labels


def get_images_path(images_dir: Path, label: str) -> tuple[Path]:
    """Search images based on labels and raise error if not found"""

    product_dir = images_dir / label[:-2]
    if not product_dir.exists():
        raise FileNotFoundError(f"Config error: {product_dir} does not exist")
    full_path = product_dir / label
    rgb = Path(f"{full_path}_RGB.tif")
    pan = Path(f"{full_path}_LH.tif")
    if not rgb.exists() or not pan.exists():
        raise FileNotFoundError(f"Missing images in {product_dir}")

    return rgb, pan


def main(config_file: str, delete_tmp: bool = True):
    """Main process: crop -> denoise -> calib -> pansharp -> reproj"""

    project_dir, roi, images_dir, image_labels = read_config(config_file)

    for label in (pbar := tqdm(image_labels, disable=False)):
        # print(f"Processing image {label}")
        pbar.set_postfix_str(label)

        # Create output directory and tmp for intermediate images
        out_dir = project_dir / label
        tmp_dir = out_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        # Exec script in tmp dir in order to use relative paths
        os.chdir(tmp_dir)

        rgb, pan = get_images_path(images_dir, label)

        # Main steps, write output to "label/tmp"
        rgb, pan = crop(rgb, pan, roi, label)
        rgb, pan = denoise_and_calibrate(rgb, pan, label)
        pxs = pansharpen(rgb, pan, label)

        # Reproject and write to absolute path in "out_dir"
        reproject(rgb, out_dir, roi, 40)
        reproject(pan, out_dir, roi, 10)
        reproject(pxs, out_dir, roi, 10)

        # Clean files
        if delete_tmp:
            shutil.rmtree(tmp_dir)
        # print("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preprocess SDGSAT-1 images")
    parser.add_argument(
        "--config-file",
        "-c",
        default=DEFAULT_CONFIG,
        help="Path for configuration (default to config.yml next to this script))",
    )
    parser.add_argument(
        "--delete-tmp",
        "-d",
        action="store_true",
        help="Only keep final reprojected images",
    )
    main(**vars(parser.parse_args()))
