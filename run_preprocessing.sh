#!/bin/bash

# Script to run preprocessing.py for each yml config file
# Usage: ./run_preprocessing.sh [config_directory]
# If no directory is provided, uses default path

# Default configs directory
DEFAULT_CONFIGS_DIR="/home/clhenry/work/latelescop/projects/LIFE/treatments/radiometrie/configs"

# Use provided directory or default
CONFIGS_DIR="${1:-$DEFAULT_CONFIGS_DIR}"

# Check if configs directory exists
if [ ! -d "$CONFIGS_DIR" ]; then
    echo "Error: Configs directory '$CONFIGS_DIR' does not exist."
    echo "Usage: $0 [config_directory]"
    exit 1
fi

# Check if preprocessing.py exists in current directory
if [ ! -f "preprocessing.py" ]; then
    echo "Error: preprocessing.py not found in current directory."
    echo "Please run this script from the directory containing preprocessing.py"
    exit 1
fi

# Count yml files
yml_count=$(find "$CONFIGS_DIR" -name "*.yml" -type f | wc -l)

if [ "$yml_count" -eq 0 ]; then
    echo "No .yml files found in '$CONFIGS_DIR'"
    exit 1
fi

echo "Found $yml_count .yml config files in: $CONFIGS_DIR"
echo "Starting preprocessing..."
echo "----------------------------------------"

# Process each yml file
for config_file in "$CONFIGS_DIR"/*.yml; do
    if [ -f "$config_file" ]; then
        filename=$(basename "$config_file")
        echo "Processing: $filename"

        # Run preprocessing with current config file
        if python preprocessing.py --config "$config_file"; then
            echo "✓ Successfully processed: $filename"
        else
            echo "✗ Failed to process: $filename"
        fi

        echo "----------------------------------------"
    fi
done

echo "Processing complete!"
