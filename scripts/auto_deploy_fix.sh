#!/usr/bin/env bash
set -e
cd /Users/apple/代码仓库/daily_stock_analysis_clean

echo "=== Building frontend ==="
cd apps/dsa-web
# skipping npm ci to save time
npm run build
cd ../..

export COPYFILE_DISABLE=1
echo "=== Packaging backend ==="
tar --no-xattrs -czvf backend_update.tar.gz api/ src/ data_provider/ main.py

echo "=== Deploying backend ==="
python3 scripts/deploy_backend.py

echo "=== Packaging frontend static files ==="
tar --no-xattrs -czvf deploy_static.tar.gz static/

echo "=== Deploying frontend static files ==="
python3 scripts/deploy_static_script.py

echo "=== ALL DONE ==="
