#!/usr/bin/env python3
############################################################################
# SDGSAT-1 Preprocessing: crop -> denoise -> calib -> pansharp -> reproj
#
# Authors: Tom Brunelle, Vincent Delbar, Camille Lhenry / La TeleScop
# Date: 2025-02-26
# License: GPLv3
# Version: 0.4
#
# Usage: python preprocessing.py [--config-file FILEPATH] [--delete-tmp]
############################################################################

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import scipy
import yaml
from osgeo import gdal, ogr, osr
from tqdm import tqdm

gdal.UseExceptions()
# os.environ["CPL_DEBUG"] = "ON"
os.environ["CPL_LOG"] = "GDAL_CPL.log"

DEFAULT_CONFIG = Path(__file__).parent / "config.yml"

# For RGB to grayscale transform
RGB_WEIGHTS = (0.2989, 0.587, 0.114)

# SDGSAT No signal value
NO_SIGNAL = 1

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

ROI_CROP_DIST = 10000

# Settings to warp final images
NODATA = 0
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


def compute_raster_extent(raster_src: gdal.Dataset):
    """Compute raster extent with gdal"""

    gt = raster_src.GetGeoTransform()
    xsize, ysize = raster_src.RasterXSize, raster_src.RasterYSize

    min_x = gt[0]
    max_y = gt[3]
    max_x = gt[0] + gt[1] * xsize
    min_y = gt[3] + gt[5] * ysize  # gt[5] is negative

    return (min_x, min_y, max_x, max_y)


def reproj_with_buffer(vector: Path, epsg: int, buffer: int):
    sql = f'-dialect SQLite -sql "SELECT Buffer(geometry, {buffer}) AS geom FROM {vector.stem}"'
    command = (
        f"ogr2ogr -f GPKG roi_buffer.gpkg "
        f'{vector} {sql} -t_srs "EPSG:{epsg}" -nln roi_buffer'
    )
    # sql = f'-sql "SELECT st_buffer(geom, {buffer}) as geom from {vector.stem}"'
    # command = (
    #     f'ogr2ogr -t_srs "EPSG:{epsg}" {sql} -nln roi_buffer roi_buffer.gpkg {vector}'
    # )
    subprocess.run(command, shell=True, check=True)
    return "roi_buffer.gpkg"


def get_projwin_intersection(vector: Path, raster: Path) -> tuple[list[float], str]:
    """Compute projwin from intersection of vector extent and raster extent"""

    # Open raster and get GeoTransform
    raster_ds = gdal.Open(raster, gdal.GA_ReadOnly)
    spatial_ref = osr.SpatialReference()
    spatial_ref.ImportFromWkt(raster_ds.GetProjection())

    # Reproject ROI layer to image SRS in order to get correct BBOX
    epsg = spatial_ref.GetAttrValue("AUTHORITY", 1)
    roi = reproj_with_buffer(vector, epsg, ROI_CROP_DIST)

    # Open vector and get extent
    vector_ds = ogr.Open(roi)
    vector_layer = vector_ds.GetLayer()
    vector_extent = vector_layer.GetExtent()  # (minX, maxX, minY, maxY)
    vector_ds = None

    # Compute raster extent
    minx, miny, maxx, maxy = compute_raster_extent(raster_ds)
    raster_ds = None

    # Compute intersection (ensure correct min/max order)
    ulx = max(minx, vector_extent[0])  # Upper Left X
    uly = min(maxy, vector_extent[3])  # Upper Left Y
    lrx = min(maxx, vector_extent[1])  # Lower Right X
    lry = max(miny, vector_extent[2])  # Lower Right Y

    # Ensure valid intersection
    if ulx >= lrx or lry >= uly:
        raise ValueError("No valid intersection between raster and vector extents!")

    return [ulx, uly, lrx, lry]


def crop(rgb: Path, pan: Path, shape: Path, image_label: str) -> tuple[Path]:
    """Crop RGB and PAN images to vector layer extent using GDAL Translate"""

    projwin = get_projwin_intersection(shape, pan)
    out_rgb = Path(f"{image_label}_RGB_CROP.tif")
    options = COMPRESS + ["PHOTOMETRIC=RGB"]
    gdal.Translate(out_rgb, rgb, projWin=projwin, creationOptions=options)
    out_pan = Path(f"{image_label}_PAN_CROP.tif")
    gdal.Translate(out_pan, pan, projWin=projwin, creationOptions=COMPRESS)

    return out_rgb, out_pan


def crop_RGE_alti(rgb_src: gdal.Dataset, rge_alti_path: str):
    """Reproject and crop RGE alti to RGB extent"""

    # Get rgb extent, resolution and epsg
    rgb_extent = compute_raster_extent(rgb_src)
    gt = rgb_src.GetGeoTransform()
    x_res, y_res = gt[1], -gt[5]
    spatial_ref = osr.SpatialReference()
    spatial_ref.ImportFromWkt(rgb_src.GetProjection())
    epsg = spatial_ref.GetAttrValue("AUTHORITY", 1)

    # Crop RGE alti in rgb extent
    crop_rge_alti_path = "RGEALTI_2_5M_CROP.tif"
    gdal.WarpOptions()
    gdal.Warp(
        str(crop_rge_alti_path),
        str(rge_alti_path),
        format="GTiff",
        dstSRS=f"EPSG:{epsg}",
        xRes=x_res,
        yRes=y_res,
        outputBounds=rgb_extent,
        resampleAlg=RESAMPLING_ALG,
        multithread=True,
        creationOptions=COMPRESS,
    )

    # Load RGE alti in array
    crop_rge_alti = gdal.Open(crop_rge_alti_path, gdal.GA_ReadOnly).ReadAsArray()

    return crop_rge_alti


def mask_snow(
    rgb_path: str,
    pan_path: str,
    rge_alti_path: str,
    altitude_min: int,
    altitude_max: int,
    srs: str,
):
    """Create snow mask for RGB and PAN using RGE alti 5 m"""

    rgb_src = gdal.Open(str(rgb_path), gdal.GA_ReadOnly)
    rgb_gt = rgb_src.GetGeoTransform()
    rgb_x_res, rgb_y_res = rgb_gt[1], -rgb_gt[5]

    # Reproject and crop RGE alti to RGB extent
    rge_alti = crop_RGE_alti(rgb_src, rge_alti_path)

    # Prepare mask output
    rgb_mask_path = "RGB_SNOW_MASK.tif"
    driver = gdal.GetDriverByName("GTiff")
    mask_src = driver.Create(
        str(rgb_mask_path),
        rgb_src.RasterXSize,
        rgb_src.RasterYSize,
        1,
        gdal.GDT_Byte,
        options=["COMPRESS=LZW"],
    )

    mask_src.SetGeoTransform(rgb_src.GetGeoTransform())
    mask_src.SetProjection(rgb_src.GetProjection())

    # Read rgb data
    rgb = rgb_src.ReadAsArray()
    red, blue, green = rgb[0, :, :], rgb[1, :, :], rgb[2, :, :]
    nodata_mask = (rgb.sum(axis=0) == 0).astype(bool)

    # Create snow mask
    # Pixel is detected as snow pixel if its satisfy the following conditions:
    rgb_snow_mask = (
        # 2. Red band is twice superior as blue and green bands
        (red > 2 * blue) & (red > 2 * green)
    ).astype(np.uint8)

    # 3. To ensure that we do not remove to much pixel in city area, mask is applied only on high altitude
    rgb_snow_mask[rge_alti < altitude_min] = 0

    # 4. Pixels above the maximum altitude are considered as snow
    rgb_snow_mask[rge_alti > altitude_max] = 1

    # 5. Remove isolated pixels (considered as snow or not) in snow mask
    rgb_snow_mask = remove_isolated_pixels(rgb_snow_mask, max_neighbors=3)
    rgb_snow_mask = (~rgb_snow_mask.astype(np.bool)).astype(np.uint8)
    rgb_snow_mask = remove_isolated_pixels(rgb_snow_mask, max_neighbors=3)
    rgb_snow_mask = (~rgb_snow_mask.astype(np.bool)).astype(np.uint8)

    # Write snow mask to file
    rgb_snow_mask = np.where(nodata_mask, 0, rgb_snow_mask)
    mask_src.WriteArray(rgb_snow_mask)

    # Warp snow mask for pan image
    pan_mask_path = str(rgb_mask_path).replace("RGB", "PAN")
    pan_src = gdal.Open(str(pan_path), gdal.GA_ReadOnly)
    pan_gt = pan_src.GetGeoTransform()
    pan_x_res, pan_y_res = pan_gt[1], -pan_gt[5]

    # Close gdal dataset before using it with gdal.Warp
    mask_src = None

    # Crop masks to zone and reproject in Lambert-93
    gdal.Warp(
        pan_mask_path,
        str(rgb_mask_path),
        xRes=pan_x_res,
        yRes=pan_y_res,
        dstSRS=f"EPSG:{srs}",
        targetAlignedPixels=True,
        resampleAlg=RESAMPLING_ALG,
        outputType=gdal.GDT_Byte,
        cutlineDSName="roi_buffer.gpkg",
        cropToCutline=True,
        creationOptions=["COMPRESS=LZW"],
        multithread=True,
    )
    gdal.Warp(
        str(rgb_mask_path),
        str(rgb_mask_path),
        xRes=rgb_x_res,
        yRes=rgb_y_res,
        dstSRS=f"EPSG:{srs}",
        targetAlignedPixels=True,
        resampleAlg=RESAMPLING_ALG,
        outputType=gdal.GDT_Byte,
        cutlineDSName="roi_buffer.gpkg",
        cropToCutline=True,
        creationOptions=["COMPRESS=LZW"],
        multithread=True,
    )

    pan_src, rgb_src = None, None


def set_noise_threshold(img: np.ndarray, percentile_value: int):
    """Set noise thresholds for each band (method A)"""
    band_nb = img.shape[0]
    thresholds = []
    for i in range(band_nb):
        band = img[i, :, :]
        band = band[(band != NODATA) & (band != NO_SIGNAL)]
        percentile = np.percentile(band, percentile_value)
        band = band[band <= percentile]
        threshold = np.median(band)
        thresholds.append(threshold)

    return thresholds


def remove_isolated_pixels(bin_image: np.ndarray, max_neighbors: int = 1) -> np.ndarray:
    """Removes isolated pixels based on neighbor counts using convolution"""

    kernel = np.ones((3, 3), dtype=int)  # 3x3 neighborhood
    kernel[1, 1] = 0  # Exclude the center pixel
    count_neighbors = scipy.signal.convolve2d(bin_image, kernel, mode="same")
    mask = np.where((bin_image == 1) & (count_neighbors >= max_neighbors), 1, 0)
    return mask


def denoise(
    img: np.ndarray,
    src: gdal.Dataset,
    percentile_value: int,
    srs: str,
    mask_noise: bool = False,
    img_type: str = "PAN",
) -> tuple[np.ndarray]:
    """Denoising images using threshold computed from percentile and remove isolated pixels"""

    if img_type == "PAN":
        nb_bands = 2
        bn_descs = ["PL", "PH"]
    else:
        nb_bands = 3
        bn_descs = ["R", "G", "B"]

    gt = src.GetGeoTransform()
    x_res, y_res = gt[1], -gt[5]

    noise_mask = np.zeros_like(img, dtype=np.int8)

    # Prepare output noise mask dataset
    noise_path = f"{img_type}_NOISE_MASK.tif"
    driver = gdal.GetDriverByName("GTiff")
    ds_noise = driver.Create(
        noise_path,
        src.RasterXSize,
        src.RasterYSize,
        nb_bands,
        gdal.GDT_Byte,
        options=["COMPRESS=LZW"],
    )
    ds_noise.SetGeoTransform(src.GetGeoTransform())
    ds_noise.SetProjection(src.GetProjection())

    # Get noise threshold per band
    thresholds = set_noise_threshold(img, percentile_value=percentile_value)

    # Check where all bands are nodata (SDGSAT nodata is 0)
    nodata_mask = (img.sum(axis=0) == 0).astype(bool)

    for i in range(nb_bands):
        nosignal_mask = (img[i] == NO_SIGNAL).astype(bool)

        valid_pixels = np.where((img[i] > thresholds[i]) & ~nodata_mask, 1, 0)
        valid_pixels = remove_isolated_pixels(valid_pixels)

        if mask_noise:
            # Apply denoising to image
            # Set pixel value to NO_SIGNAL outside of valid pixels mask
            img[i] = np.where(valid_pixels, img[i], NO_SIGNAL)

        # fill noise mask
        noise_mask[i] = np.where(valid_pixels, 0, 1)
        noise_mask[i] = np.where(nosignal_mask, 0, noise_mask[i])
        noise_mask[i] = np.where(nodata_mask, 0, noise_mask[i])

    # Save noise mask
    for bn, bn_desc in zip(range(nb_bands), bn_descs):
        ds_noise.GetRasterBand(bn + 1).WriteArray(noise_mask[bn])
        ds_noise.GetRasterBand(bn + 1).SetDescription(bn_desc)

    ds_noise = None

    # Crop mask to zone
    srs = srs.replace("EPSG:", "")
    gdal.Warp(
        noise_path,
        noise_path,
        xRes=x_res,
        yRes=y_res,
        dstSRS=f"EPSG:{srs}",
        targetAlignedPixels=True,
        resampleAlg=RESAMPLING_ALG,
        outputType=gdal.GDT_Byte,
        cutlineDSName="roi_buffer.gpkg",
        cropToCutline=True,
        creationOptions=["COMPRESS=LZW"],
        multithread=True,
    )

    return img, nodata_mask, thresholds


def denoise_and_calibrate(
    rgb: Path,
    pan: Path,
    image_label: str,
    pan_percentile: int,
    rgb_percentile: int,
    srs: str,
    mask_noise: bool,
) -> tuple[Path]:
    """
    Calibration of the RGB and PAN images with Numpy
    Using the following formula : L = DN * Gain + Bias
    Force a value of 1 for black (image background) and 0 for nodata
    Multiply by 10^5 to transform radiance from W/m2/sr/μm to nW/cm/sr/μm
    Mask noise in original image or only save binary mask depending on mask_noise option.
    """

    dtype = gdal.GDT_Float32
    driver = gdal.GetDriverByName("GTiff")

    ds_rgb = gdal.Open(str(rgb), gdal.GA_ReadOnly)
    nbands = ds_rgb.RasterCount
    assert nbands == len(CALIB_RGB), "RGB band count does not match calib values dict"

    # Prepare output RGB dataset
    out_rgb = Path(f"{image_label}_RGB_CALIB.tif")
    cols, rows = ds_rgb.RasterXSize, ds_rgb.RasterYSize
    options = COMPRESS + ["PHOTOMETRIC=RGB"]
    out_ds_rgb = driver.Create(str(out_rgb), cols, rows, nbands, dtype, options=options)
    out_ds_rgb.SetGeoTransform(ds_rgb.GetGeoTransform())
    out_ds_rgb.SetProjection(ds_rgb.GetProjection())

    # Compute and write each calibrated band one by one
    data = ds_rgb.ReadAsArray().astype(np.float32)

    data, nodata_mask, rgb_thresholds = denoise(
        data, ds_rgb, rgb_percentile, srs, mask_noise=mask_noise, img_type="RGB"
    )

    # Always close GDAL datasets !
    ds_rgb = None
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

    ds_pan = gdal.Open(str(pan), gdal.GA_ReadOnly)

    # Prepare output PAN dataset
    out_pan = Path(f"{image_label}_PAN_CALIB.tif")
    out_ds_pan = driver.Create(
        str(out_pan), ds_pan.RasterXSize, ds_pan.RasterYSize, 1, dtype, options=COMPRESS
    )
    out_ds_pan.SetGeoTransform(ds_pan.GetGeoTransform())
    out_ds_pan.SetProjection(ds_pan.GetProjection())

    # Read data
    data = ds_pan.ReadAsArray().astype(np.float32)

    data = np.delete(data, 2, axis=0)  # drop "HDR" band

    data, nodata_mask, pan_thresholds = denoise(
        data, ds_pan, pan_percentile, srs, mask_noise=mask_noise, img_type="PAN"
    )

    # For PAN compute mean of calibrated PL and PH bands
    for bn, (gain, bias) in CALIB_PAN.items():
        array = np.where(data[bn - 1] > 1, (data[bn - 1] * gain + bias) * 1e5, 1)
        data[bn - 1] = np.where(nodata_mask, NODATA, array)
    arr_mean = np.mean(data, axis=0)
    out_ds_pan.GetRasterBand(1).WriteArray(arr_mean)
    out_ds_pan.GetRasterBand(1).SetNoDataValue(NODATA)

    out_ds_pan, ds_pan = None, None

    return out_rgb, out_pan, rgb_thresholds, pan_thresholds


def reproject(image: Path, out_dir: Path, res: int, srs: str) -> Path:
    """Reprojection with forced target resolution and cutline using buffered ROI"""

    out_file = out_dir / (image.stem + "_REPROJ.tif")
    is_pxs = image.stem.endswith("_PXS")
    srs = srs.replace("EPSG:", "")
    gdal.Warp(
        str(out_file),
        str(image),
        format="GTiff",
        outputType=gdal.GDT_UInt16,
        dstAlpha=is_pxs,
        dstNodata=None if is_pxs else NODATA,
        dstSRS=f"EPSG:{srs}",
        xRes=res,
        yRes=res,
        targetAlignedPixels=True,
        resampleAlg=RESAMPLING_ALG,
        cutlineDSName="roi_buffer.gpkg",
        cropToCutline=True,
        multithread=True,
        creationOptions=COMPRESS,
    )
    compute_stats(out_file)
    if is_pxs:
        build_overviews(out_file, [2, 4, 8, 16])

    return out_file


def merge(config, products_to_merge: dict):
    """Merge reprojected images"""

    for date in products_to_merge:
        products = products_to_merge[date]
        merge_dir = config["project_dir"] / "_".join(products[0].split("_")[:3])
        merge_dir.mkdir(exist_ok=True, parents=True)

        tmp_dir = merge_dir / "tmp"
        tmp_dir.mkdir(exist_ok=True, parents=True)

        img_types = ["RGB", "PAN"]

        img_paths = {img_type: [] for img_type in img_types}
        snow_mask_paths = {img_type: [] for img_type in img_types}
        noise_mask_paths = {img_type: [] for img_type in img_types}

        # Retrieve image and mask paths
        for label in products:
            out_dir = config["project_dir"] / label
            out_tmp_dir = config["project_dir"] / label / "tmp"
            img_product_paths = list(out_dir.glob("*.tif"))
            snow_mask_product_paths = list(out_tmp_dir.glob("*SNOW_MASK.tif"))
            noise_mask_product_paths = list(out_tmp_dir.glob("*NOISE_MASK.tif"))
            for img_type in img_types:
                img_paths[img_type].append(
                    [path for path in img_product_paths if img_type in path.name][0]
                )
                noise_mask_paths[img_type].append(
                    [
                        path
                        for path in noise_mask_product_paths
                        if img_type in path.name
                    ][0]
                )
                if img_type in img_types and len(snow_mask_product_paths) > 0:
                    snow_mask_paths[img_type].append(
                        [
                            path
                            for path in snow_mask_product_paths
                            if img_type in path.name
                        ][0]
                    )

        # Merge each image type
        for img_type in img_types:
            output_img = merge_dir / f"{merge_dir.name}_{img_type}.tif"
            imgs_to_merge = [str(p) for p in img_paths[img_type]]
            merge_cmd = "gdal_merge" if os.name == "nt" else "gdal_merge.py"
            img_command = [
                merge_cmd,
                "-o",
                str(output_img),
                "-a_nodata",
                "0",
                "-co",
                "COMPRESS=LZW",
                "-co",
                "PREDICTOR=2",
            ]

            # Merge noise masks
            noise_masks_to_merge = [str(p) for p in noise_mask_paths[img_type]]
            noise_output_mask = tmp_dir / f"{img_type}_NOISE_MASK.tif"
            snow_mask_command = [
                merge_cmd,
                "-o",
                str(noise_output_mask),
                "-n",
                "0",  # Treat 0 as NoData
                "-co",
                "COMPRESS=LZW",
                "-co",
                "PREDICTOR=2",
            ]
            subprocess.run(
                snow_mask_command + noise_masks_to_merge,
                check=True,
            )

            # Merge snow masks
            if len(snow_mask_paths[img_type]) != 0:
                snow_masks_to_merge = [str(p) for p in snow_mask_paths[img_type]]
                snow_output_mask = tmp_dir / f"{img_type}_SNOW_MASK.tif"
                snow_mask_command = [
                    merge_cmd,
                    "-o",
                    str(snow_output_mask),
                    "-n",
                    "0",  # Treat 0 as NoData
                    "-co",
                    "COMPRESS=LZW",
                    "-co",
                    "PREDICTOR=2",
                ]
                subprocess.run(
                    snow_mask_command + snow_masks_to_merge,
                    check=True,
                )

            # Merge images
            subprocess.run(
                img_command + imgs_to_merge,
                check=True,
            )


def read_config(config_file: str, mask_noise: bool, delete_tmp: bool):
    """Load configuration and raises errors if needed. Save configuration file in result dir."""

    with open(config_file, "r") as f:
        config = yaml.safe_load(f)

    # Check mandatory keys
    mandatory_keys = [
        "project_dir",
        "images_dir",
        "products",
        "pan_percentile",
        "rgb_percentile",
        "epsg",
    ]
    for key in mandatory_keys:
        if key not in config:
            raise ValueError(f"Missing key {key} in config file")

    # Check percentile value
    if not (0 <= config["pan_percentile"] <= 100):
        raise ValueError(
            f"PAN percentile value must be between 0 and 100, got {config['pan_percentile']}"
        )
    if not (0 <= config["rgb_percentile"] <= 100):
        raise ValueError(
            f"RGB percentile value must be between 0 and 100, got {config['rgb_percentile']}"
        )

    # Check mandatory keys for snow products
    if "snow_products" in config.keys():
        mandatory_keys = ["rge_alti", "altitude_min", "altitude_max"]
        for key in mandatory_keys:
            if key not in config:
                raise ValueError(
                    f"Missing key {key} in config file to mask snow products"
                )
    else:
        config["snow_products"] = []

    # Create output dir
    config["project_dir"] = Path(config["project_dir"])
    config["project_dir"].mkdir(parents=True, exist_ok=True)

    # Save config with all parameters
    saved_config = config.copy()
    saved_config["mask_noise"] = mask_noise
    saved_config["delete_tmp"] = delete_tmp
    saved_config["project_dir"] = str(config["project_dir"])  # yml can't store Path
    with open(config["project_dir"] / "config.yml", "w") as f:
        yaml.safe_dump(saved_config, f)

    # Check paths
    config["images_dir"] = Path(config["images_dir"])
    if not config["images_dir"].exists():
        raise FileNotFoundError(str(config["images_dir"]))

    config["region_of_interest"] = Path(config["region_of_interest"])
    if (
        "region of interest" in config.keys()
        and not config["region_of_interest"].exists()
    ):
        raise FileNotFoundError(str(config["region_of_interest"]))

    if "rge_alti" in config.keys():
        config["rge_alti"] = Path(config["rge_alti"])
    if "rge_alti" in config.keys() and not config["rge_alti"].exists():
        raise FileNotFoundError(str(config["rge_alti"]))

    return config


def get_images_path(images_dir: Path, label: str) -> tuple[Path]:
    """Search images based on labels and raise error if not found"""

    product_dir = images_dir / label[:-2]
    if not product_dir.exists():
        raise FileNotFoundError(str(product_dir))
    full_path = product_dir / label
    rgb = Path(f"{full_path}_RGB.tif")
    pan = Path(f"{full_path}_LH.tif")
    if not rgb.exists():
        raise FileNotFoundError(str(rgb))
    if not pan.exists():
        raise FileNotFoundError(str(pan))

    return rgb, pan


def main(config_file: str, mask_noise: bool = False, delete_tmp: bool = False):
    """Main process: crop -> denoise -> calib -> reproj"""

    config = read_config(config_file, mask_noise, delete_tmp)

    # Skip already processed product
    products = []
    config["project_dir"].mkdir(parents=True, exist_ok=True)
    subdirs = [d.name for d in config["project_dir"].iterdir() if d.is_dir()]
    for product in config["products"]:
        if product in subdirs:
            print(f"Product {product} has already been processed, skipping.")
        else:
            products.append(product)

    # Get product to merge by regrouping by date
    product_dates = {}
    for product in products:
        date = product.split("_")[2]
        if date not in product_dates:
            product_dates[date] = []
        product_dates[date].append(product)

    products_to_merge = {
        date: items for date, items in product_dates.items() if len(items) > 1
    }

    for label in (pbar := tqdm(products, disable=False)):
        pbar.set_postfix_str(label)

        # Create output directory and tmp for intermediate images
        out_dir = config["project_dir"] / label
        tmp_dir = out_dir / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        # Exec script in tmp dir in order to use relative paths
        os.chdir(tmp_dir)

        rgb, pan = get_images_path(config["images_dir"], label)

        # Main steps, write output to "label/tmp"
        rgb, pan = crop(rgb, pan, config["region_of_interest"], label)
        if label in config["snow_products"]:
            mask_snow(
                rgb,
                pan,
                config["rge_alti"],
                config["altitude_min"],
                config["altitude_max"],
                config["epsg"],
            )

        rgb, pan, rgb_thresholds, pan_thresholds = denoise_and_calibrate(
            rgb,
            pan,
            label,
            config["pan_percentile"],
            config["rgb_percentile"],
            config["epsg"],
            mask_noise,
        )

        # Save rgb and pan noise thresholds
        thresholds = {}
        thresholds["R"] = str(rgb_thresholds[0])
        thresholds["G"] = str(rgb_thresholds[1])
        thresholds["B"] = str(rgb_thresholds[2])
        thresholds["PL"] = str(pan_thresholds[0])
        thresholds["PH"] = str(pan_thresholds[1])
        with open(tmp_dir / "noise_thresholds.json", "w", encoding="utf-8") as f:
            json.dump(thresholds, f, ensure_ascii=False, indent=4)

        # Reproject and write to absolute path in "out_dir"
        reproject(rgb, out_dir, 40, config["epsg"])
        reproject(pan, out_dir, 10, config["epsg"])

    # Merging image and mask if necessary
    if len(products_to_merge) > 0:
        print("Merging products...")
        merge(config, products_to_merge)

    # Clean files
    if delete_tmp:
        shutil.rmtree(tmp_dir)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Preprocess SDGSAT-1 images")
    parser.add_argument(
        "--config-file",
        "-c",
        default=DEFAULT_CONFIG,
        help="Path for configuration (default to config.yml next to this script))",
    )
    parser.add_argument(
        "--mask-noise",
        "-mn",
        action="store_true",
        help="Mask noise in final images",
    )
    parser.add_argument(
        "--delete-tmp",
        "-d",
        action="store_true",
        help="Only keep final reprojected images",
    )
    main(**vars(parser.parse_args()))
