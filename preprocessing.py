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

def crop_images(path_rgb, path_pan, shapefile, output_dir, image_label):
    """Cropping the RGB and PAN images with Gdal Warp"""
    cropped_rgb = os.path.join(output_dir, f"{image_label}_CROPPED_RGB.tif")
    cropped_pan = os.path.join(output_dir, f"{image_label}_CROPPED_PAN.tif") #-crop_to_cutline
    run_command(f"gdalwarp -overwrite -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -cutline {shapefile} -ot Int16 -dstnodata -9999 {path_rgb} {cropped_rgb}")
    run_command(f"gdalwarp -overwrite -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -cutline {shapefile} -ot Int16 -dstnodata -9999 {path_pan} {cropped_pan}")
    return cropped_rgb, cropped_pan

    
def denoise_image(imput_rgb, input_pan, output_dir, image_label):
    """
    Denoising the PAN and RGB images
    Script for RGB : transform in grayscale radiance, apply threshold (5), remove isolated pixels, apply the mask
    Script for PAN : apply threshold to both bands LH / PH (3), remove isolated pixels, buffer the light area, apply the mask
    """
    denoised_rgb = os.path.join(output_dir, f"{image_label}_DENOISED_RGB.tif")
    base, ext = os.path.splitext(denoised_rgb)
    mask_rgb = base.replace('RGB', 'MASK_RGB') + ext

    denoised_pan = os.path.join(output_dir, f"{image_label}_DENOISED_PAN.tif")
    base, ext = os.path.splitext(denoised_pan)
    mask_pan = base.replace('PAN', 'MASK_PAN') + ext

    run_command(f"python scripts/denoised_RGB.py {imput_rgb} {denoised_rgb} {mask_rgb}")
    run_command(f"python scripts/denoised_PAN.py {input_pan} {denoised_pan} {mask_pan}")
    return denoised_rgb, denoised_pan

def calibrate_images(denoised_rgb, denoised_pan, output_dir, image_label):
    """
    Calibration of the RGB and PAN images with GDAL Calc with the formula : L = DN * Gain + Bias
    Band     Gain           Bias
    PL  0.00008832      0.0000167808
    PH  0.00008757      0.0000183897
    R   0.00001354      0.0000136754
    G   0.00000507      0.000006084
    B   0.0000099253    0.0000099253

    Multiplication by 10^5 to transform the radiance W/m2/sr/μm in nW\cm\sr\μm
    """
    calibrated_rgb = os.path.join(output_dir, f"{image_label}_CALIBRATED_RGB.tif")
    calibrated_pan = os.path.join(output_dir, f"{image_label}_CALIBRATED_PAN.tif")
    # Calibration commands
    #run_command(f'otbcli_BandMathX -il {denoised_rgb} -out {calibrated_rgb}"?&gdal:co:COMPRESS=DEFLATE&gdal:co:PREDICTOR=2" -exp "im1b1>1?(im1b1*0.00001354+0.0000136754)*10^5:0;im1b2>1?(im1b2*0.00000507+0.000006084)*10^5:0;im1b3>1?(im1b3*0.0000099253+0.0000099253)*10^5:0"')
    run_command(f'gdal_calc -A {denoised_rgb} --A_band=1 --outfile=bande1.tif --calc="where((A>1), ((A*0.00001354 + 0.0000136754) * 10**5), 0)"  --co="COMPRESS=DEFLATE" --co="PREDICTOR=2"  --NoDataValue=-9999 --type="Float32" ')
    run_command(f'gdal_calc -A {denoised_rgb} --A_band=2 --outfile=bande2.tif --calc="where((A>1), ((A*0.00000507 + 0.000006084) * 10**5), 0)"  --co="COMPRESS=DEFLATE" --co="PREDICTOR=2"  --NoDataValue=-9999 --type="Float32"')
    run_command(f'gdal_calc -A {denoised_rgb} --A_band=3 --outfile=bande3.tif --calc="where((A>1), ((A*0.0000099253 + 0.0000099253) * 10**5), 0)"  --co="COMPRESS=DEFLATE" --co="PREDICTOR=2"  --NoDataValue=-9999 --type="Float32"')
    run_command(f'gdal_merge -ot Float32 -separate -o {calibrated_rgb} -co "COMPRESS=DEFLATE" -co "PREDICTOR=2" bande1.tif bande2.tif bande3.tif -a_nodata -9999')
    files_to_delete = ["bande1.tif","bande2.tif","bande3.tif"]
    for file_path in files_to_delete:
        os.remove(file_path)

    run_command(f'gdal_calc -A {denoised_pan} --A_band=1 --outfile=bande1.tif --calc="where((A>1), ((A*0.00008832 + 0.0000167808) * 10**5), 0)" --co="COMPRESS=DEFLATE" --co="PREDICTOR=2" --NoDataValue=-9999 --type="Float32"')
    run_command(f'gdal_calc -A {denoised_pan} --A_band=2 --outfile=bande2.tif --calc="where((A>1), ((A*0.00008757 + 0.0000183897) * 10**5), 0)" --co="COMPRESS=DEFLATE" --co="PREDICTOR=2" --NoDataValue=-9999 --type="Float32"')
    run_command(f'gdal_calc -A bande1.tif -B bande2.tif --outfile={calibrated_pan} --calc="(A*0.5 + B*0.5)" --co="COMPRESS=DEFLATE" --co="PREDICTOR=2" --NoDataValue=-9999 --type="Float32"')
    files_to_delete = ["bande1.tif","bande2.tif"]
    for file_path in files_to_delete:
        os.remove(file_path)
    #run_command(f'otbcli_BandMathX -il {denoised_pan} -out {temp_file} -exp "im1b1>1?(im1b1*0.00008832+0.0000167808)*10^5:0;im1b2>1?(im1b2*0.00008757+0.0000183897)*10^5:0"')
    #run_command(f'otbcli_BandMathX -il {temp_file} -out {calibrated_pan}"?&gdal:co:COMPRESS=DEFLATE&gdal:co:PREDICTOR=2" -exp "im1b1*0.5+im1b2*0.5"')
    #os.remove(temp_file)
    return calibrated_rgb, calibrated_pan


def pansharpen(calibrated_rgb, calibrated_pan, output_dir, image_label):
    """Performs pansharpening using GDAL with bilinear resampling."""
    pansharpened_output = os.path.join(output_dir, f"{image_label}_PANSHARP.tif")
    temp_file = "tmp.tif"
    run_command(f"gdal_pansharpen -nodata -9999 -spat_adjust intersection -threads ALL_CPUS -r bilinear {calibrated_pan} {calibrated_rgb} {temp_file}")
    run_command(f'gdalwarp -dstnodata -9999 -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES {temp_file} {pansharpened_output}')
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
    calibrated_pan = os.path.join(output_dir_image_inter, f"{image_label}_CALIBRATED_PAN.tif") #-crop_to_cutline 
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -tr 10 10 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {pansharp_image} {reprojected_pansharp}")
    run_command(f"gdal_edit -ro -stats {reprojected_pansharp}")
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -tr 40 40 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {calibrated_rgb} {reprojected_rgb}")
    run_command(f"gdal_edit -ro -stats {reprojected_rgb}")
    run_command(f"gdalwarp -dstnodata -9999 -cutline {shapefile} -tr 10 10 -tap -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES -r near -t_srs EPSG:2154 {calibrated_pan} {reprojected_pan}")
    run_command(f"gdal_edit -ro -stats {reprojected_pan}")
    return reprojected_pansharp, reprojected_rgb, reprojected_pan

def main(config_path):
    # Load configuration
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)
    
    image_path = config['image_path']
    image_labels = config['image']

    for i in range(0, len(image_labels)):
        image_label = image_labels[i]
        full_path = f'{image_path}/{image_label[:-2]}/{image_label}_'
        path_rgb = f'{full_path}RGB.tif'
        path_pan = f'{full_path}LH.tif'
        shapefile = config['ze']
        output_dir = config['project_dir']
        os.makedirs(output_dir, exist_ok=True)

        #create directory
        output_dir_image_inter = os.path.join(output_dir, image_label, "output_intermediaires")
        os.makedirs(output_dir_image_inter)

        # Processing steps
        cropped_rgb, cropped_pan = crop_images(path_rgb, path_pan, shapefile, output_dir_image_inter, image_label)
        denoised_rgb, denoised_pan = denoise_image(cropped_rgb, cropped_pan, output_dir_image_inter, image_label)
        calibrated_rgb, calibrated_pan = calibrate_images(denoised_rgb, denoised_pan, output_dir_image_inter, image_label)
        pansharpened_image = pansharpen(calibrated_rgb, calibrated_pan, output_dir_image_inter, image_label)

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
