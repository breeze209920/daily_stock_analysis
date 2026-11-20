set -e
mkdir -p /root/dsa_brotli_build
cp -n /data/tmp_build/build3.sh /root/dsa_brotli_build/ 2>/dev/null || true
cp -n /data/tmp_build/brotli_build.tgz /root/dsa_brotli_build/ 2>/dev/null || true
rm -rf /data/tmp_build /tmp/bb /tmp/sig /tmp/sig2 /tmp/sig.c /tmp/sig.err /tmp/ngx_module.h
echo "cleanup ok"; ls -1 /root/dsa_brotli_build
