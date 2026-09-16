#!/bin/bash
set -e

echo "=== [1/4] 构建最新 Web 前端静态资源 ==="
cd apps/dsa-web
npm run build

echo "=== [2/4] 同步资源到 iOS 原生工程 (Capacitor Sync) ==="
npx cap sync ios

echo "=== [3/4] 使用 xcodebuild 进行无证书编译构建 (Release-iphoneos) ==="
cd ios/App
rm -rf build

export DVTDisableAppStoreReceiptFetching=YES

xcodebuild -project App.xcodeproj -scheme App -configuration Release -sdk iphoneos \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  CODE_SIGN_IDENTITY="" \
  AD_HOC_CODE_SIGNING_ALLOWED=YES \
  -skipMacroValidation \
  -scmProvider system \
  -clonedSourcePackagesDirPath .build \
  SYMROOT="$(pwd)/build" build

echo "=== [4/4] 打包无证书 iOS IPA 文件 ==="
APP_DIR="build/Release-iphoneos/App.app"
if [ ! -d "$APP_DIR" ]; then
    echo "❌ 错误: App 构建产物目录未找到: $APP_DIR"
    exit 1
fi

rm -rf Payload App.ipa
mkdir -p Payload
cp -r "$APP_DIR" Payload/
zip -qry App.ipa Payload
rm -rf Payload

mkdir -p ../../../../static/downloads
cp App.ipa ../../../../static/downloads/App.ipa
cp App.ipa ../../../../static/App.ipa
mv App.ipa ../../../../App.ipa

echo "✅ 成功生成无证书 iOS IPA 文件: App.ipa"
ls -lh ../../../../App.ipa

