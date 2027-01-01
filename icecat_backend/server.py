import base64, hmac
import gzip, xml.etree.ElementTree as ET
import os, json, urllib.request, urllib.parse, concurrent.futures, threading, time, re
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from html import escape
from urllib.error import HTTPError
SEEDS=[("LEGO",x,"Construcción") for x in ["75375","76961","42151","76419","31151","10316","10696","31058","75379","76271","10329","31147","60430","60404","42638","43249"]]
SEEDS += [("Ravensburger",x,"Juegos y puzzles") for x in ["26048","27597","27460","15004"]]
TOKEN=os.getenv("ICECAT_API_TOKEN","")
CONTENT=os.getenv("ICECAT_CONTENT_TOKEN","")
REVIEW_PASSWORD=os.getenv("PLAYDUEL_REVIEW_PASSWORD","")
READY=os.getenv("ICECAT_PUBLIC_APPROVED","").lower()=="true"
LOCK=threading.Lock()
CACHE={}
ERRORS=[]
LAST=0
LOADING=False
INDEX={}
TESTED=0
PROBE={}
def fetch(url,headers=None,limit=5000000):
    req=urllib.request.Request(url,headers=headers or {})
    with OPENER.open(req,timeout=25) as r:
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
def diagnostic(e):
    result={"status":e.code}
    try:
        j=json.loads(e.read(16384))
        n=j.get("StatusCode")
        if isinstance(n,int) or (isinstance(n,str) and n.isdigit()):
            result["icecatCode"]=int(n)
    except Exception: pass
    return result

def probe():
    try:
        query=urllib.parse.urlencode({"lang":"EN","icecat_id":"56195846"})
        raw,_=fetch("https://live-origin.icecat.biz/api?"+query,{"api-token":TOKEN,"content-token":CONTENT})
        j=json.loads(raw)
        return {"status":200,"dataReceived":isinstance(j.get("data"),dict)}
    except HTTPError as e: return diagnostic(e)
    except Exception: return {"error":"Connection or response error"}

def discover():
    url="https://data.icecat.biz/export/freexml/EN/2295.vertical.files.index.xml.gz"
    selected=[]
    seen=set()
    count=0
    eligible=0
    root=None
    try:
        req=urllib.request.Request(url,headers={"Api-Token":TOKEN})
        with OPENER.open(req,timeout=60) as response:
            with gzip.GzipFile(fileobj=response) as stream:
                for event,el in ET.iterparse(stream,events=("start","end")):
                    if root is None: root=el
                    if event!="end" or el.tag.split("}")[-1]!="file": continue
                    count+=1
                    p=el.attrib
                    pid=p.get("Product_ID","")
                    if pid.isdigit() and p.get("Limited","").lower()!="yes" and p.get("Quality") in ("ICECAT","SUPPLIER") and p.get("HighPic") and pid not in seen:
                        eligible+=1
                        seen.add(pid)
                        if len(selected)<20:
                            selected.append(("Icecat",pid,"Juguetes"))
                    root.clear()
                    if count>=5000 or len(selected)>=20: break
        return selected,{"status":200,"scanned":count,"eligible":eligible,"partial":True}
    except HTTPError as e: return [],diagnostic(e)
    except Exception: return [],{"error":"Index download or parsing failed","scanned":count}

def product(seed):
    brand,code,cat=seed
    query=urllib.parse.urlencode({"lang":"EN","icecat_id":code} if brand=="Icecat" else {"lang":"EN","Brand":brand,"ProductCode":code})
    try:
        raw,_=fetch("https://live-origin.icecat.biz/api?"+query,{"api-token":TOKEN,"content-token":CONTENT,"Accept":"application/json"})
        j=json.loads(raw)
        if not isinstance(j.get("data"),dict): return None, {"code":code,"error":"Icecat did not return product","status":j.get("Code")}
        d=j["data"]; g=d.get("GeneralInfo") or {}
        gallery=[x for x in (d.get("Gallery") or []) if x.get("Type") in ("ProductImage","PackshotFront-Center","ProductPackagingImage") and str(x.get("IsPrivate","0"))=="0"]
        gallery.sort(key=lambda x:(x.get("Type")!="PackshotFront-Center",x.get("IsMain")!="Y"))
        main=d.get("Image") or {}
        if isinstance(main,dict): gallery.append({"Pic":main.get("HighPic") or main.get("Pic500x500") or main.get("LowPic")})
        for pic in gallery[:3]:
            url=pic.get("Pic500x500") or pic.get("Pic")
            if not url or not allowed(url): continue
            try:
                with OPENER.open(urllib.request.Request(url),timeout=15) as r:
                    mime=r.headers.get_content_type(); img=r.read(5000001)
                if mime not in ("image/jpeg","image/png","image/webp") or not 1000<len(img)<=5000000: continue
                if not (img.startswith(b"\xff\xd8\xff") or img.startswith(b"\x89PNG\r\n\x1a\n") or (img[:4]==b"RIFF" and img[8:12]==b"WEBP")): continue
                title=g.get("Title") or g.get("ProductName") or brand+" "+code
                brand=str(g.get("Brand") or brand)
                return {"id":brand+"-"+code,"name":str(title),"brand":brand,"code":code,"category":cat,"source":"Icecat","image":"/image/"+brand+"-"+code,"bytes":img,"mime":mime},None
            except Exception: continue
        return None,{"code":code,"error":"No eligible product photograph"}
    except HTTPError as e: return None,{"code":code,"error":"Icecat HTTP error",**diagnostic(e)}
    except Exception: return None,{"code":code,"error":"Connection or invalid response"}
def refresh():
    global LOADING,LAST,CACHE,ERRORS,INDEX,TESTED,PROBE
    try:
        records={}; errors=[]
        PROBE=probe()
        seeds,INDEX=discover()
        TESTED=len(seeds)
        for seed in seeds:
            item,error=product(seed)
            if item: records[item["id"]]=item
            if error: errors.append(error)
            time.sleep(1)
        with LOCK: CACHE=records; ERRORS=errors; LAST=time.time()
        print(json.dumps({"event":"icecat_diagnostic_v2","probe":PROBE,"index":INDEX,"tested":TESTED,"valid":len(records),"errors":errors}),flush=True)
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
    def review_auth(self):
        if not REVIEW_PASSWORD:
            self.send(b"Configure PLAYDUEL_REVIEW_PASSWORD in Render.", "text/plain",503)
            return False
        try:
            header=self.headers.get("Authorization","")
            if header.startswith("Basic "):
                supplied=base64.b64decode(header[6:],validate=True).decode("utf-8")
                if hmac.compare_digest(supplied.encode(),("jpsueiro:"+REVIEW_PASSWORD).encode()):
                    return True
        except Exception: pass
        self.send_response(401)
        self.send_header("WWW-Authenticate",'Basic realm="PLAYDUEL private review", charset="UTF-8"')
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length","0")
        self.end_headers()
        return False
    def do_GET(self):
        path=urllib.parse.urlparse(self.path).path
        if path=="/review" or path.startswith("/review/"):
            if not self.review_auth(): return
            schedule()
            if path=="/review":
                return self.send(Path(__file__).with_name("review.html").read_bytes(),"text/html; charset=utf-8")
            if path=="/review/catalog":
                with LOCK:
                    products=[{**{k:v for k,v in p.items() if k not in ("bytes","mime","image")},"image":"/review/image/"+urllib.parse.quote(p["id"],safe=""),"sizeBytes":len(p["bytes"])} for p in CACHE.values()]
                return self.send({"products":products,"loading":LOADING,"tested":TESTED,"errors":ERRORS})
            if path.startswith("/review/image/"):
                p=CACHE.get(urllib.parse.unquote(path[len("/review/image/"):]))
                if p: return self.send(p["bytes"],p["mime"])
            return self.send({"error":"Not found"},status=404)
        if path=="/healthz": return self.send({"ok":True})
        if path=="/api/status":
            schedule(); return self.send({"configured":bool(TOKEN and CONTENT),"loading":LOADING,"tested":TESTED,"probe":PROBE,"index":INDEX,"valid":len(CACHE),"errors":ERRORS,"publicApproved":READY})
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
