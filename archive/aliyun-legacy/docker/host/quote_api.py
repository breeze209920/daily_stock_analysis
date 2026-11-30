# -*- coding: utf-8 -*-
"""
实时行情API服务
从腾讯财经接口获取A股实时行情，返回JSON
端口: 8001
"""
import json
import re
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

def code_to_tencent(code):
    """将6位股票代码转为腾讯格式 sh/sz + code"""
    code = str(code).zfill(6)
    if code.startswith(("6", "9")):
        return "sh" + code
    elif code.startswith(("0", "2", "3")):
        return "sz" + code
    elif code.startswith(("4", "8")):
        return "bj" + code
    return "sh" + code

def fetch_quotes(codes):
    """批量获取实时行情，返回 dict[code] = {name, price, change_rate, change_amount, high, low, open, prev_close}"""
    if not codes:
        return {}
    
    # 分批，每批最多50只
    results = {}
    batch_size = 50
    for i in range(0, len(codes), batch_size):
        batch = codes[i:i+batch_size]
        tencent_codes = [code_to_tencent(c) for c in batch]
        url = "https://qt.gtimg.cn/q=" + ",".join(tencent_codes)
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code == 200:
                r.encoding = "gbk"
                results.update(parse_tencent_response(r.text))
        except Exception as e:  # noqa: BLE001 - CLI/CI 脚本有意 print 或探测降级（审计 H3 第九批）
            print(f"[ERROR] fetch batch failed: {e}")
    return results

def parse_tencent_response(text):
    """解析腾讯行情响应文本"""
    results = {}
    # 格式: v_sh600540="1~新赛股份~600540~5.90~6.56~6.20~..."
    pattern = r'v_(\w+)="([^"]*)"'
    for match in re.finditer(pattern, text):
        full_code = match.group(1)  # sh600540
        data_str = match.group(2)
        fields = data_str.split("~")
        if len(fields) < 35:
            continue
        code = fields[2]
        try:
            results[code] = {
                "code": code,
                "name": fields[1],
                "price": float(fields[3]) if fields[3] else 0,
                "prev_close": float(fields[4]) if fields[4] else 0,
                "open": float(fields[5]) if fields[5] else 0,
                "volume": int(fields[6]) if fields[6] else 0,
                "change_amount": float(fields[31]) if len(fields) > 31 and fields[31] else 0,
                "change_rate": float(fields[32]) if len(fields) > 32 and fields[32] else 0,
                "high": float(fields[33]) if len(fields) > 33 and fields[33] else 0,
                "low": float(fields[34]) if len(fields) > 34 and fields[34] else 0,
                "time": fields[30] if len(fields) > 30 else "",
            }
        except (ValueError, IndexError):
            continue
    return results

class QuoteHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)
        
        if path == "/quote":
            codes_str = params.get("codes", [""])[0]
            codes = [c.strip() for c in codes_str.split(",") if c.strip()]
            quotes = fetch_quotes(codes)
            self.send_json({"quotes": quotes, "count": len(quotes)})
        elif path == "/health":
            self.send_json({"status": "ok"})
        else:
            self.send_json({"error": "not found"}, 404)
    
    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    
    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.end_headers()
    
    def log_message(self, format, *args):
        pass  # 静默日志

if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", 8001), QuoteHandler)
    print("Quote API server running on port 8001")
    server.serve_forever()
