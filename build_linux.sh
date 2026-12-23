#!/bin/sh
# Offline C++17 build. Run without sudo from a trusted source tree.
set -eu
cd "$(dirname "$0")"
${CXX:-g++} -O2 -std=c++17 -I third_party/vulkan rdna4_stress.cpp -ldl -o rdna4_stress
if [ "${1:-}" = "--with-ai" ]; then
    ${CXX:-g++} -O2 -std=c++17 rdna4_aiprobe.cpp -ldl -o rdna4_aiprobe
fi
echo "Built ./rdna4_stress. Run python3 sweetspot.py --dry-run or see backends/linux/README.md."
