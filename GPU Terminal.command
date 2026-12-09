#!/bin/bash
# Double-click to open the GPU Price Terminal. Keep this window open while you use it.
cd "$(dirname "$0")"
exec python3 -m gpuprices app
