"""Bounded, reversible Chat views. The transcript, original evidence and call pairs stay intact."""
import base64
from collections import deque
import hashlib
import re

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def read_output(items, key, offset):
    if not re.fullmatch('[0-9a-f]{64}', key) or not 0 <= offset < 10**7:
        return None
    for row in items:
        s = row.get("content")
        if row.get("role") == "tool" and isinstance(s, str) and digest(s) == key and offset < len(s):
            end = min(offset + 8000, len(s))
            return dict(sha256=key, offset=offset, total_chars=len(s), text=s[offset:end],
                        next_offset=end if end < len(s) else None)
    return None

def image_info(row):
    parts = row.get('content')
    if row.get('role') != 'user' or not isinstance(parts, list) or len(parts)!=2:
        return None
    if not all(isinstance(p,dict) for p in parts) or parts[1].get('type')!='image_url':
        return None
    label = parts[0].get('text','')
    match = re.fullmatch(r'Task image .+ \(sha256 ([0-9a-f]{64})\)', label)
    img = parts[1].get('image_url')
    if not match or not isinstance(img,dict):
        return None
    url = img.get('url','')
    if not url.startswith('data:image/') or ';base64,' not in url:
        return None
    try:
        raw = base64.b64decode(url.split(';base64,',1)[1],validate=True)
    except ValueError:
        return None
    if hashlib.sha256(raw).hexdigest()!=match[1]:
        return None
    return match[1], label, len(url)

class View:
    def __init__(self):
        self.samples = deque(maxlen=4)
        self.retired = set()
        self.selected = set()
        self.last_cut = 0
        self.turn = 0
        self.stats = {}

    def observe(self, raw):
        p = raw.get('prompt_tokens')
        c = (raw.get('prompt_tokens_details') or {}).get('cached_tokens')
        if type(p) is int and type(c) is int and 0<=c<=p and p>0:
            self.samples.append((p,c))
        else:
            self.samples.clear()
        self.turn += 1

    def project(self, messages):
        # Reuse the previous view until the measured hit rate and volume warrant a
        # single change. Never grow a moving cut every turn. No model summaries.
        total = sum(x for x,_ in self.samples)
        cached = sum(x for _,x in self.samples)
        poor = (len(self.samples)==4 and total>=20000 and cached*2<total)
        consider = poor and self.turn-self.last_cut>=8
        old_results, old_images = [], []
        ntools = answers = 0
        seen = set()
        for i in range(len(messages)-1,-1,-1):
            row = messages[i]
            if row.get('role')=='assistant':
                answers += 1
            if row.get('role')=='tool':
                ntools += 1
                s = row.get('content')
                if ntools>6 and answers and isinstance(s,str) and len(s)>2400:
                    loc = digest(s)
                    old_results.append((i,(row.get('tool_call_id'),loc),s))
            elif row.get('role')=='user':
                parts = row.get('content')
                if not isinstance(parts,list) or not parts or not isinstance(parts[0],dict):
                    continue
                tag = parts[0].get('text','')
                # Only retire images explicitly labelled by the attachment path.
                if not isinstance(tag,str) or not tag.startswith('Task image '):
                    continue
                if tag in seen or answers<6:
                    seen.add(tag)
                    continue
                seen.add(tag)
                if consider or self.retired:
                    found = image_info(row)
                    if found:
                        old_images.append((i,*found))
        new_tools = [(k,len(s)-1600) for i,k,s in old_results if k not in self.selected]
        new_images = [key for i,key,_,_ in old_images if key not in self.retired]
        cut = consider and (sum(size for _,size in new_tools)>=12000 or len(new_images)>=4)
        if cut:
            self.selected.update(k for k,_ in new_tools)
            self.retired.update(new_images)
            self.last_cut = self.turn
        result = list(messages)
        trimmed = tools = images = encoded = 0
        for i,k,s in old_results:
            if k not in self.selected:
                continue
            note = f"\n[Partial older result. Retrieve original with fh-context read-output {k[1]} 0]\n"
            shortened = s[:900]+note+s[-550:]
            result[i] = dict(messages[i],content=shortened)
            trimmed += len(s)-len(shortened)
            tools += 1
        for i,key,label,size in old_images:
            if key not in self.retired:
                continue
            result[i] = dict(role='user',content=f"{label} [stored locally. Use fh-context recall-image {key}]")
            images+=1
            encoded+=size
        self.stats=dict(window_input=total,window_cached=cached,changed=cut,
                        shortened_results=tools,omitted_chars=trimmed,stored_images=images,
                        omitted_image_bytes=encoded)
        return result


def wire_images(items):
    """Pure, replay-stable projection. No mutation of the full working context.
    A checkpoint developer note never advances age. Leave unrecognized inputs intact.
    """
    result=list(items)
    age=total=saved=count=0
    for i in range(len(items)-1,-1,-1):
        row=items[i]
        if row.get("role")=="tool" or row.get("type")=="function_call_output":
            age+=1
            continue
        parts=row.get("content")
        if row.get("role")!="user" or not isinstance(parts,list) or len(parts)!=2:continue
        if not all(isinstance(p,dict) for p in parts):continue
        img=parts[1]
        responses=img.get("type")=="input_image"
        val=img.get("image_url")
        url=val if responses else val.get("url") if isinstance(val,dict) else None
        if not isinstance(url,str) or not parts[0].get("text","").startswith("Task image "):continue
        total+=len(url)
        if age<3 or (age<6 and total<384*1024) or len(url)<2048:continue
        found=image_info(dict(role="user",content=[parts[0],dict(type="image_url",image_url=dict(url=url))]) if responses else row)
        if not found:continue
        key,label,size=found
        note=f"{label} [stored locally. Use fh-context recall-image {key}]"
        result[i]=dict(row,content=[dict(type="input_text",text=note)] if responses else note)
        saved+=size-len(note)
        count+=1
    return result,dict(images=count,net_payload_chars=saved)
