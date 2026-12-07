import re
import time
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import socks  # noqa: F401
    SOCKS_AVAILABLE = True
except ImportError:
    SOCKS_AVAILABLE = False

DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}
IP_PORT_PATTERN = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}$')

def check_local_ip_is_vn(logger):
    logger("\n[INIT] 🔎 Đang kiểm tra IP gốc của máy...")
    try:
        res = requests.get("http://ip-api.com/json/", timeout=5).json()
        if res.get("countryCode") == "VN":
            logger(f"   -> 🇻🇳 IP gốc của bạn là Việt Nam ({res.get('query')}). BỎ QUA VPN/PROXY để chạy tốc độ tối đa!")
            return True
        else:
            logger(f"   -> 🌍 IP gốc là {res.get('countryCode')} ({res.get('query')}). Sẽ kích hoạt cào Proxy Việt Nam.")
            return False
    except Exception as e:
        logger(f"   -> ⚠️ Lỗi check IP: {e}. Mặc định sẽ sử dụng Proxy.")
        return False

def test_proxy_ping(ip_port, target_url, protocol="http", timeout=8):
    try:
        req_proto = "socks5h" if protocol == "socks5" else protocol
        proxies = {
            "http": f"{req_proto}://{ip_port}",
            "https": f"{req_proto}://{ip_port}"
        }
        start_time = time.time()
        req = requests.get(target_url, proxies=proxies, timeout=timeout, headers=DEFAULT_HEADERS)
        if 200 <= req.status_code < 400:
            return time.time() - start_time
        return None
    except requests.exceptions.InvalidSchema:
        return None
    except Exception:
        return None

def test_cached_proxies(settings, logger):
    logger("\n[GIAI ĐOẠN 0] 🔎 KIỂM TRA PROXY CŨ ĐÃ LƯU TRONG CONFIG...")
    alive_proxies = {"vtv": None, "tv360": None}
    
    for platform in ["vtv", "tv360"]:
        cache_str = settings.get(f"{platform}_proxy")
        if cache_str:
            logger(f"   -> Test {platform.upper()} Proxy cũ: {cache_str}")
            
            if "://" in cache_str:
                protocol, ip_port = cache_str.split("://")
            else:
                protocol, ip_port = "http", cache_str
                
            target = "https://vtvgo.vn" if platform == "vtv" else "https://tv360.vn"
            ping = test_proxy_ping(ip_port, target, protocol)
            
            if ping is not None:
                logger(f"      ✅ Sống (Ping: {ping:.2f}s)")
                alive_proxies[platform] = {"ip": ip_port, "protocol": protocol}
            else:
                logger("      ❌ Đã chết.")
                
    return alive_proxies

def prepare_global_proxies(logger):
    logger("\n[GIAI ĐOẠN 1] 🔎 TẢI DANH SÁCH PROXY VIỆT NAM TỪ NHIỀU NGUỒN (PROXYSCRAPE, PROXIFLY, GEONODE)...")
    if not SOCKS_AVAILABLE:
        logger("   ⚠️ Thư viện PySocks (requests[socks]) chưa được cài đặt — các Proxy SOCKS4/SOCKS5 sẽ không ping được qua requests.")

    raw_pool = []
    proxyscrape_sources = [
        ("http", "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&proxy_format=ipport&format=text&protocol=http&anonymity=all&country=vn&timeout=10000"),
        ("socks5", "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&proxy_format=ipport&format=text&protocol=socks5&anonymity=all&country=vn&timeout=10000"),
        ("socks4", "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&proxy_format=ipport&format=text&protocol=socks4&anonymity=all&country=vn&timeout=10000")
    ]

    for protocol, url in proxyscrape_sources:
        try:
            res = requests.get(url, headers=DEFAULT_HEADERS, timeout=10)
            if res.status_code == 200:
                count = 0
                for line in res.text.splitlines():
                    ip_port = line.strip()
                    if IP_PORT_PATTERN.match(ip_port):
                        raw_pool.append({'ip': ip_port, 'protocol': protocol})
                        count += 1
                logger(f"      [Tải File] ProxyScrape {protocol.upper()}: Lấy được {count} IPs.")
        except Exception as e:
            logger(f"      [Lỗi] Không tải được ProxyScrape {protocol}: {e}")

    # Nguồn bổ sung 1: Proxifly Vietnam
    try:
        res = requests.get("https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/VN/data.txt", headers=DEFAULT_HEADERS, timeout=10)
        if res.status_code == 200:
            count = 0
            for line in res.text.splitlines():
                entry = line.strip()
                if "://" in entry:
                    proto, ip_port = entry.split("://", 1)
                    proto = proto.lower().strip()
                    ip_port = ip_port.strip()
                    if proto in ("http", "https", "socks4", "socks5") and IP_PORT_PATTERN.match(ip_port):
                        raw_pool.append({'ip': ip_port, 'protocol': proto})
                        count += 1
                elif IP_PORT_PATTERN.match(entry):
                    raw_pool.append({'ip': entry, 'protocol': 'http'})
                    count += 1
            logger(f"      [Tải File] Proxifly VN: Lấy được {count} IPs.")
    except Exception as e:
        logger(f"      [Lỗi] Không tải được Proxifly VN: {e}")

    # Nguồn bổ sung 2: GeoNode Vietnam API
    try:
        res = requests.get("https://proxylist.geonode.com/api/proxy-list?limit=100&page=1&country=VN&sort_by=lastChecked&sort_type=desc", headers=DEFAULT_HEADERS, timeout=10)
        if res.status_code == 200:
            data = res.json().get("data", [])
            count = 0
            for item in data:
                ip = str(item.get("ip", "")).strip()
                port = str(item.get("port", "")).strip()
                ip_port = f"{ip}:{port}"
                if not IP_PORT_PATTERN.match(ip_port):
                    continue
                protocols = [p.lower() for p in (item.get("protocols") or []) if p.lower() in ("http", "https", "socks5", "socks4")]
                if protocols:
                    for proto in protocols:
                        raw_pool.append({'ip': ip_port, 'protocol': proto})
                    count += 1
            logger(f"      [Tải File] GeoNode VN: Lấy được {count} IPs.")
    except Exception as e:
        logger(f"      [Lỗi] Không tải được GeoNode VN: {e}")

    proto_priority = {"http": 0, "https": 1, "socks5": 2, "socks4": 3}
    unique_proxies = {}
    for p in raw_pool:
        ip = p['ip']
        proto = p['protocol']
        if not SOCKS_AVAILABLE and proto in ("socks4", "socks5"):
            continue
        if ip not in unique_proxies or proto_priority.get(proto, 9) < proto_priority.get(unique_proxies[ip], 9):
            unique_proxies[ip] = proto

    vn_proxies = [{'ip': ip, 'protocol': protocol} for ip, protocol in unique_proxies.items()]
    vn_proxies.sort(key=lambda x: proto_priority.get(x['protocol'], 9))
    logger(f"   [Hoàn tất Tiền Xử Lý] Kho đạn có {len(vn_proxies)} IP chuẩn Việt Nam.")
    return vn_proxies

def get_best_proxy_for_target(vn_proxies, target_platform, exclude_set, logger):
    if not vn_proxies:
        logger("   ⚠️ Kho IP Việt Nam trống (không tải được danh sách Proxy nào).")
        return None, "http"

    candidates = [p for p in vn_proxies if p['ip'] not in exclude_set]
    if not candidates:
        logger("   ⚠️ Đã thử hết toàn bộ Proxy trong kho (không còn IP nào khả dụng).")
        return None, "http"

    target_url = "https://vtvgo.vn" if target_platform == "vtv" else "https://tv360.vn"
    logger(f"\n   [Ping Server] Đang kiểm tra song song {len(candidates)} Proxy vào {target_url} (Timeout 8s)...")

    best_ip = None
    best_protocol = "http"
    best_ping = 999

    executor = ThreadPoolExecutor(max_workers=min(20, len(candidates)))
    try:
        future_map = {
            executor.submit(test_proxy_ping, p['ip'], target_url, p['protocol'], 8): p
            for p in candidates
        }
        for future in as_completed(future_map):
            proxy_data = future_map[future]
            ip_port = proxy_data['ip']
            protocol = proxy_data['protocol']
            try:
                ping_time = future.result()
            except Exception:
                ping_time = None

            if ping_time is not None:
                logger(f"      -> ✅ Sống: {ip_port} | Giao thức: {protocol.upper()} | Ping: {ping_time:.2f}s")
                if ping_time < best_ping:
                    best_ping = ping_time
                    best_ip = ip_port
                    best_protocol = protocol

                if ping_time < 2.5:
                    logger(f"   ⚡ Tốc độ nhanh (< 2.5s). Chọn ngay {ip_port} ({protocol.upper()})!")
                    executor.shutdown(wait=False, cancel_futures=True)
                    return best_ip, best_protocol
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    if best_ip:
        logger(f"   🏆 Quét xong. Chốt IP tốt nhất: {best_ip} ({best_protocol.upper()}) (Ping: {best_ping:.2f}s)")
        return best_ip, best_protocol

    logger(f"   ❌ Toàn bộ {len(candidates)} IP Việt Nam đều không ping được tới {target_url}.")
    return None, "http"