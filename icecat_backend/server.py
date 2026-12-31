import os, json, urllib.request, urllib.parse, concurrent.futures, threading, time, re
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from html import escape
from urllib.error import HTTPError
SEEDS=[("LEGO",x,"Construcción") for x in ["75375","76961","42151","76419","31151","10316","10696","31058","75379","76271","10329","31147","60430","60404","42638","43249"]]
SEEDS += [("Ravensburger",x,"Juegos y puzzles") for x in ["26048","27597","27460","15004"]]
TOKEN=os.getenv("ICECAT_API_TOKEN","")
CONTENT=os.getenv("ICECAT_CONTENT_TOKEN","")
READY=os.getenv("ICECAT_PUBLIC_APPROVED","").lower()=="true"
LOCK=threading.Lock()
CACHE={}
ERRORS=[]
LAST=0
LOADING=False
def fetch(url,headers=None,limit=5000000):
    req=urllib.request.Request(url,headers=headers or {})
    with urllib.request.urlopen(req,timeout=15) as r:
        data=r.read(limit+1)
        if len(data)>limit: raise ValueError("Response exceeds size limit")
        return data,r.headers.get_content_type()
def allowed(url):
    p=urllib.parse.urlparse(url)
    return p.scheme=="https" and p.hostname and (p.hostname=="icecat.biz" or p.hostname.endswith(".icecat.biz") or p.hostname=="icecat.com" or p.hostname.endswith(".icecat.com"))
class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not allowed(newurl): raise ValueError("Untrusted redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)
OPENER=urllib.request.build_opener(SafeRedirect())
def product(seed):
    brand,code,cat=seed
    query=urllib.parse.urlencode({"lang":"EN","Brand":brand,"ProductCode":code,"content":"essentialinfo,image,gallery"})
    try:
        raw,_=fetch("https://live-origin.icecat.biz/api?"+query,{"api-token":TOKEN,"content-token":CONTENT,"Accept":"application/json"})
        j=json.loads(raw)
        if j.get("msg")!="OK": return None, {"code":code,"error":"Icecat did not return product","status":j.get("Code")}
        d=j["data"]; g=d.get("GeneralInfo") or {}
        gallery=[x for x in (d.get("Gallery") or []) if x.get("Type") in ("ProductImage","PackshotFront-Center","ProductPackagingImage") and str(x.get("IsPrivate","0"))=="0"]
        gallery.sort(key=lambda x:(x.get("Type")!="PackshotFront-Center",x.get("IsMain")!="Y"))
        for pic in gallery[:3]:
            url=pic.get("Pic500x500") or pic.get("Pic")
            if not url or not allowed(url): continue
            try:
                with OPENER.open(urllib.request.Request(url),timeout=15) as r:
                    mime=r.headers.get_content_type(); img=r.read(5000001)
                if mime not in ("image/jpeg","image/png","image/webp") or not 1000<len(img)<=5000000: continue
                if not (img.startswith(b"\xff\xd8\xff") or img.startswith(b"\x89PNG\r\n\x1a\n") or (img[:4]==b"RIFF" and img[8:12]==b"WEBP")): continue
                title=g.get("Title") or g.get("ProductName") or brand+" "+code
                return {"id":brand+"-"+code,"name":str(title),"brand":brand,"code":code,"category":cat,"source":"Icecat","image":"/image/"+brand+"-"+code,"bytes":img,"mime":mime},None
            except Exception: continue
        return None,{"code":code,"error":"No eligible product photograph"}
    except HTTPError as e: return None,{"code":code,"error":"Icecat HTTP error","status":e.code}
    except Exception: return None,{"code":code,"error":"Connection or invalid response"}
def refresh():
    global LOADING,LAST,CACHE,ERRORS
    try:
        records={}; errors=[]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for item,error in pool.map(product,SEEDS):
                if item: records[item["id"]]=item
                if error: errors.append(error)
        with LOCK: CACHE=records; ERRORS=errors; LAST=time.time()
    finally:
        with LOCK: LOADING=False
def schedule():
    global LOADING
    with LOCK:
        if TOKEN and CONTENT and not LOADING and time.time()-LAST>86400:
            LOADING=True; threading.Thread(target=refresh,daemon=True).start()
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,data,mime="application/json",status=200):
        if not isinstance(data,bytes): data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status); self.send_header("Content-Type",mime); self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff"); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        path=urllib.parse.urlparse(self.path).path
        if path=="/healthz": return self.send({"ok":True})
        if path=="/api/status":
            schedule(); return self.send({"configured":bool(TOKEN and CONTENT),"loading":LOADING,"tested":len(SEEDS) if LAST else 0,"valid":len(CACHE),"errors":ERRORS,"publicApproved":READY})
        if path=="/api/catalog":
            schedule()
            return self.send({"products":[{k:v for k,v in p.items() if k not in ("bytes","mime")} for p in CACHE.values()] if READY else [],"loading":LOADING,"approved":READY})
        if path.startswith("/image/") and READY:
            p=CACHE.get(path[7:])
            if p: return self.send(p["bytes"],p["mime"])
        if path=="/": return self.send(Path(__file__).with_name("pilot.html").read_bytes(),"text/html; charset=utf-8")
        return self.send({"error":"Not found"},status=404)
if __name__=="__main__":
    schedule()
    ThreadingHTTPServer(("0.0.0.0",int(os.getenv("PORT","10000"))),Handler).serve_forever()
