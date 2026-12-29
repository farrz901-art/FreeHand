"""Trusted JPEG chunk transport. Temporary bytes never enter the project output directory."""
import base64,subprocess
def _picture(raw,ext,page,crop,side):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS=30000000
    x,y,w,h=crop
    if ext==".pdf":
        if page<1:raise ValueError()
        try:
            import contextlib,io as _stream
            with contextlib.redirect_stdout(_stream.StringIO()):
                try:import pymupdf as fitz
                except ImportError:import fitz
        except ImportError:
            env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"}
            p=str(page)
            info=subprocess.run(['/usr/bin/pdfinfo','-f',p,'-l',p,'-'],input=raw,capture_output=True,timeout=3,env=env)
            m=re.search(rb'(?m)^Page(?:\s+\d+)? size:\s*([0-9.]+) x ([0-9.]+)',info.stdout)
            if not m:raise ValueError("size")
            a,b=map(float,m.groups())
            if re.search(rb'(?m)^Page(?:\s+\d+)? rot:\s*(?:90|270)',info.stdout):a,b=b,a
            scale=min(10.,side/max(a*w,b*h))
            cmd=['/usr/bin/pdftoppm','-f',p,'-l',p,'-singlefile','-r',str(scale*72),
                 '-x',str(int(a*x*scale)),'-y',str(int(b*y*scale)),
                 '-W',str(max(1,round(a*w*scale))),'-H',str(max(1,round(b*h*scale))),'-png','-']
            raw=subprocess.run(cmd,input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=6,env=env,check=True).stdout
        else:
            with fitz.open(stream=raw,filetype="pdf") as doc:
                p=doc[page-1];a,b=p.rect.width,p.rect.height
                f=min(10.,side/max(a*w,b*h))
                raw=p.get_pixmap(matrix=fitz.Matrix(f,f),clip=fitz.Rect(a*x,b*y,a*(x+w),b*(y+h))).tobytes("png")
        x,y,w,h=0,0,1,1
    elif page not in (0,1) or ext not in (".png",".jpg",".jpeg",".webp"):raise ValueError()
    with Image.open(io.BytesIO(raw),formats=["PNG","JPEG","WEBP"]) as im:
        a,b=im.size
        if a*b>30000000:raise ValueError()
        im=im.crop((int(x*a),int(y*b),min(a,round((x+w)*a)),min(b,round((y+h)*b))))
        if min(im.size)<2:raise ValueError()
        im=im.convert("RGBA")
        canvas=Image.new("RGB",im.size,"white")
        canvas.paste(im,mask=im.getchannel("A"))
        return canvas

def png_view(raw,crop,side):
    """Bounded task-side PNG fallback for minimal task images with no Pillow.
    Only noninterlaced 8-bit gray/GA/RGB/RGBA. Drop all metadata, never a whole page for a crop.
    """
    import struct,zlib
    sig=b'\x89PNG\r\n\x1a\n'
    if not raw.startswith(sig) or len(raw)>16<<20:raise ValueError()
    pos=8;parts=[];header=None
    for _ in range(4096):
        if pos+12>len(raw):raise ValueError()
        n=int.from_bytes(raw[pos:pos+4],'big');t=raw[pos+4:pos+8];end=pos+8+n
        if end+4>len(raw) or zlib.crc32(raw[pos+4:end])!=int.from_bytes(raw[end:end+4],'big'):raise ValueError()
        b=raw[pos+8:end];pos=end+4
        if t==b'IHDR' and header is None and n==13:header=b
        elif t==b'IDAT' and header:parts.append(b)
        elif t==b'IEND' and not n and pos==len(raw):break
        elif t in (b'tRNS',b'acTL',b'fcTL') or t[0]<97 or not header:raise ValueError()
    else:raise ValueError()
    if not header or not parts:raise ValueError()
    w,h,depth,color,comp,fil,inter=struct.unpack('>IIBBBBB',header)
    c={0:1,2:3,4:2,6:4}.get(color)
    if depth!=8 or not c or comp or fil or inter or min(w,h)<2 or max(w,h)>10000 or w*h>6000000:raise ValueError()
    stride=w*c+1
    decoder=zlib.decompressobj()
    try:raw=decoder.decompress(b''.join(parts),stride*h+1)
    except zlib.error:raise ValueError() from None
    if len(raw)!=stride*h or not decoder.eof or decoder.unused_data:raise ValueError()
    x,y,a,b=crop
    l,u,r,d=int(x*w),int(y*h),min(w,round((x+a)*w)),min(h,round((y+b)*h))
    if min(r-l,d-u)<2:raise ValueError()
    rows=[];prior=bytearray(stride-1)
    for i in range(d):
        off=i*stride;kind=raw[off]
        line=bytearray(raw[off+1:off+stride])
        if kind>4:raise ValueError()
        if kind:
            for j,val in enumerate(line):
                left=line[j-c] if j>=c else 0
                above=prior[j]
                if kind==4:
                    diag=prior[j-c] if j>=c else 0
                    da=abs(above-diag);db=abs(left-diag);dc=abs(left+above-2*diag)
                    pred=left if da<=db and da<=dc else above if db<=dc else diag
                else:pred=left if kind==1 else above if kind==2 else (left+above)//2
                line[j]=(val+pred)&255
        if i>=u:rows.append(bytes(line[l*c:r*c]))
        prior=line
    def chunk(t,b):
        return struct.pack('>I',len(b))+t+b+struct.pack('>I',zlib.crc32(t+b))
    width,height=r-l,d-u
    cap=131072 if crop==[0,0,1,1] else 196608
    for target in sorted({side,1100,900,720,512},reverse=True):
        scale=min(1.,target/max(width,height))
        nx,ny=max(1,round(scale*width)),max(1,round(scale*height))
        xs=[int((i+.5)*width/nx)*c for i in range(nx)]
        buf=bytearray()
        for j in range(ny):
            row=rows[int((j+.5)*height/ny)]
            buf.append(0)
            if nx==width:buf.extend(row)
            else:buf.extend(b''.join(row[p:p+c] for p in xs))
        frame=sig+chunk(b'IHDR',struct.pack('>II',nx,ny)+header[8:])+chunk(b'IDAT',zlib.compress(buf,6))+chunk(b'IEND',b'')
        if len(frame)<=cap:return frame,[nx,ny],[width,height]
    raise ValueError("budget")

def render(root,row,query):
    name=row["path"];raw=read(root,name)
    if hashlib.sha256(raw).hexdigest()!=row["sha256"]:raise ValueError("changed")
    if query.get("member"):
        if not name.lower().endswith(".zip"):raise ValueError()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            name=query["member"]
            if not allowed(name) or z.namelist().count(name)!=1 or z.getinfo(name).file_size>32<<20:raise ValueError()
            raw=z.read(name)
    crop=query["crop"];page=query["page"]
    overview=crop==[0,0,1,1]
    side=query.get('side',1568 if overview else 1280)
    if side not in (1280,1568):raise ValueError()
    ext=PurePosixPath(name).suffix.lower()
    try:im=_picture(raw,ext,page,crop,side)
    except ImportError:
        if ext!=".png" or page not in (0,1):raise
        payload,size,original=png_view(raw,crop,side)
        rec=[["visual",hashlib.sha256(payload).hexdigest()],["pixels",size],
             ["source_crop_pixels",original],["page",page],["xywh",crop],["png_fallback","native" if size==original else "sampled"]]
        if query.get("ocr"):rec.append(["ocr_unverified",{"state":"unavailable"}])
        return dict(id=row["id"],status="partial",sha256=row["sha256"],matches=rec,
                    jpeg=base64.b64encode(payload).decode("ascii"))
    original=list(im.size)
    # Dense linework needs the larger overview. Do not invent resolution for small bitmap crops.
    if overview and side==1568:
        histogram=im.convert("L").resize((400,400)).histogram()
        if sum(histogram[:222])<4500:side=1280
    cap=131072 if overview else 196608
    for n in (side,1280,1100,960,800):
        im.thumbnail((n,n),3)
        for quality in (89,80,70):
            stream=io.BytesIO();im.save(stream,"JPEG",quality=quality,optimize=True)
            payload=stream.getvalue()
            if len(payload)<=cap:
                rec=[["visual",hashlib.sha256(payload).hexdigest()],["pixels",list(im.size)],
                     ["source_crop_pixels",original],["page",page],["xywh",crop],["quality",quality]]
                if query.get("ocr"):
                    rec.append(["ocr_unverified",read_ocr(im)])
                return dict(id=row["id"],status="partial",sha256=row["sha256"],matches=rec,
                    jpeg=base64.b64encode(payload).decode("ascii"))
    raise ValueError("budget")

def read_ocr(im):
    if not os.path.isfile("/usr/bin/tesseract"):return {"state":"unavailable","check":"inspect original image"}
    o=io.BytesIO();im.save(o,'PNG')
    try:
        p=subprocess.run(['/usr/bin/tesseract','stdin','stdout','-l','eng','--psm','11','tsv'],input=o.getvalue(),timeout=6,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','OMP_THREAD_LIMIT':'1'})
        if not p.returncode:
            words=[]
            for s in p.stdout.decode("utf8","replace").splitlines()[1:]:
                row=s.split("\t")
                if len(row)!=12 or not row[11].strip():continue
                x,y,w,h=map(int,row[6:10])
                words.append([row[11][:24],[round(q/r,4)for q,r in zip([x,y,w,h],im.size*2)],int(float(row[10]))])
                if len(json.dumps(words,ensure_ascii=False).encode())>640:
                    words.pop()
                    break
            if words:return dict(state="lead_only",xywh_in_crop=words,check="Partial. Confirm digits, symbols and units on the original.")
    except (ValueError,OSError,subprocess.TimeoutExpired):pass
    return {"state":"unreadable","check":"inspect original image"}

def tile(root,row,q,token):
    try:
        value=render(root,row,q)
    except (ValueError,IndexError,ImportError,OSError,KeyError,zipfile.BadZipFile,subprocess.CalledProcessError):
        # Unrenderable input is different from a corrupt, missing or truncated wire frame.
        if hashlib.sha256(read(root,row["path"])).hexdigest()!=row["sha256"]:raise ValueError("changed")
        return dict(id=row["id"],sha256=row["sha256"],status="visual_unavailable",matches=[])
    raw=base64.b64decode(value.pop("jpeg"))
    if not re.fullmatch('[a-f0-9]{32}',token):raise ValueError()
    if len(raw)>21000:
        with open('/tmp/fh-img-'+token,'xb',opener=lambda p,flags:os.open(p,flags,0o600))as f:f.write(raw)
    value.update(length=len(raw),block=base64.b64encode(raw[:21000]).decode(),offset=0)
    return value
if __name__=="__main__":
    print(json.dumps(tile(*json.loads(sys.argv[1])),separators=(',',':')))
