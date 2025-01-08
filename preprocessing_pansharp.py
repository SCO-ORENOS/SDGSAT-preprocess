#!/usr/bin/env python3

import os
import subprocess
import argparse
import yaml

def run_command(command):
    """Executes a shell command"""
    try:
        print(f"Running: {command}")
        subprocess.run(command, check=True, shell=True)
    except subprocess.CalledProcessError as e:
        print(f"Error: {e}")
        exit(1)

def pansharpen(output_dir, image_label):
    """Performs pansharpening using GDAL with bilinear resampling."""
    pansharpened_output = os.path.join(output_dir, f"{image_label}_PANSHARPENED.tif")
    temp_file = "tmp.tif"
    calibrated_rgb = os.path.join(output_dir, f"{image_label}_CALIBRATED_RGB.tif")
    calibrated_pan = os.path.join(output_dir, f"{image_label}_CALIBRATED_PAN.tif")
    run_command(f"gdal_pansharpen -spat_adjust intersection -threads ALL_CPUS -r bilinear {calibrated_pan} {calibrated_rgb} {temp_file}")
    run_command(f'gdalwarp -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES {temp_file} {pansharpened_output}')
    run_command(f"gdal_edit -ro -stats {pansharpened_output}")
    run_command(f"gdaladdo -ro --config COMPRESS_OVERVIEW DEFLATE --config PREDICTOR_OVERVIEW 2 --config NUM_THREADS ALL_CPUS {pansharpened_output}")
    os.remove(temp_file)
    return pansharpened_output


def reprojection(pansharp_image, shapefile, output_dir_image_fin, output_dir_image_inter, image_label):
    """Reprojection in EPSG 2154 with Near method for resampling"""
    reprojected_pansharp = os.path.join(output_dir_image_fin, f"{image_label}_REPROJECTED_PANSHARP.tif")
    reprojected_rgb = os.path.join(output_dir_image_fin, f"{image_label}_REPROJECTED_RGB.tif")
    reprojected_pan = os.path.join(output_dir_image_fin, f"{image_label}_REPROJECTED_PAN.tif")
    calibrated_rgb = os.path.join(output_dir_image_inter, f"{image_label}_CALIBRATED_RGB.tif")
    calibrated_pan = os.path.join(output_dir_image_inter, f"{image_label}_CALIBRATED_PAN.tif")
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -crop_to_cutline -tr 10 10 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {pansharp_image} {reprojected_pansharp}")
    run_command(f"gdal_edit -ro -stats {reprojected_pansharp}")
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -crop_to_cutline -tr 40 40 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {calibrated_rgb} {reprojected_rgb}")
    run_command(f"gdal_edit -ro -stats {reprojected_rgb}")
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -crop_to_cutline -tr 10 10 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {calibrated_pan} {reprojected_pan}")
    run_command(f"gdal_edit -ro -stats {reprojected_pan}")
    return reprojected_pansharp, reprojected_rgb, reprojected_pan

def main(config_path):
    # Load configuration
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)
    
    image_labels = config['image']
    shapefile = config['ze']

    for i in range(0, len(image_labels)):
        image_label = image_labels[i]
        output_dir = config['project_dir']
        os.makedirs(output_dir, exist_ok=True)
        
        #create directory
        output_dir_image_inter = os.path.join(output_dir, image_label, "output_intermediaires")
        os.makedirs(output_dir_image_inter, exist_ok=True)
        
        # Processing steps
        pansharpened_image = pansharpen(output_dir_image_inter, image_label) 

        #create directory
        output_dir_image_fin = os.path.join(output_dir, image_label, "output_finaux")
        os.makedirs(output_dir_image_fin, exist_ok=True)
        
        # Reprojection
        reprojection(pansharpened_image,shapefile, output_dir_image_fin, output_dir_image_inter, image_label)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Pre process SDGSAT images")
    parser.add_argument("--config", "-cf", required=True, help="Path to the configuration file")
    args = parser.parse_args()
    main(args.config)
