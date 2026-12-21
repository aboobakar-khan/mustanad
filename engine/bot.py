import json, os, sys, time, httpx
TOKF='/home/ubuntu/rag/bot_token'
RTOKF='/home/ubuntu/rag/v3/rtoken'
TOK=os.environ.get('BOT_TOKEN','').strip()
if not TOK:
    if not os.path.exists(TOKF): print('no bot token at '+TOKF, flush=True); sys.exit(1)
    TOK=open(TOKF).read().strip()
RT=open(RTOKF).read().strip() if os.path.exists(RTOKF) else os.environ.get('RAG_TOKEN','')
API='https://api.telegram.org/bot'+TOK
ASK='http://127.0.0.1:8080/ask?k='+RT
MAX=3800
RETRY_SECONDS=float(os.environ.get('RETRY_SECONDS','60'))
GREETINGS={'/start','/help','hi','hii','hello','hey','salam','salaam','assalam','assalamu','asalam','aoa','salam!','سلام','السلام','السلام علیکم','ہیلو','ہائے','ہیلو!'}
WELCOME="This is Mustanad, a fiqh library bot.\n\nI answer from the books on the shelf: Hanafi, Maliki, Shafi'i and Hanbali fiqh, with usul, hadith, tafsir, aqida, qawa'id, fatawa and the rest alongside them. Every statement I give cites the book, volume and page.\n\nI reply in the language you ask in, English or Urdu.\n\nTry:\n- What is the ruling on wiping over leather socks?\n- خفین پر مسح کرنے کا حکم کیا ہے؟\n\nIf a school has nothing on your question, I say so rather than leaving it out."

def split_msg(text):
    text=(text or '').strip()
    if len(text)<=MAX: return [text] if text else []
    parts=[]; cur=''
    for para in text.split('\n\n'):
        while len(para)>MAX:
            cut=para.rfind('. ',0,MAX)
            cut=MAX if cut<200 else cut+1
            if cur: parts.append(cur); cur=''
            parts.append(para[:cut].strip()); para=para[cut:].strip()
        cand=(cur+'\n\n'+para).strip() if cur else para
        if len(cand)>MAX:
            if cur: parts.append(cur)
            cur=para
        else: cur=cand
    if cur: parts.append(cur)
    return [p for p in parts if p]

def api(c, method, payload=None, params=None, timeout=70):
    for attempt in range(3):
        try:
            r=c.post(f'{API}/{method}', json=payload, params=params, timeout=timeout) if payload is not None else c.get(f'{API}/{method}', params=params, timeout=timeout)
            d=r.json() if r.content else {}
            if r.status_code==429:
                wait=int((d.get('parameters') or {}).get('retry_after') or 5)
                print('429 on',method,'sleep',wait,flush=True); time.sleep(min(wait,60)); continue
            return d
        except Exception as e:
            print('net err',method,str(e)[:160],flush=True); time.sleep(3)
    return {}

def send(c, chat_id, text):
    for part in split_msg(text):
        d=api(c,'sendMessage',{'chat_id':chat_id,'text':part,'disable_web_page_preview':True})
        if not d.get('ok'): print('send failed',str(d)[:200],flush=True)

def ask_engine(c, q):
    deadline=time.time()+RETRY_SECONDS
    backoff=[2,3,5,8,13,21]; i=0
    while True:
        try:
            r=c.post(ASK, json={'q':q}, timeout=240)
            if r.status_code!=200: raise RuntimeError('engine http '+str(r.status_code))
            return r.json()
        except Exception as e:
            print('engine attempt failed:',str(e)[:120],flush=True)
            left=deadline-time.time()
            if left<=0: return None
            time.sleep(min(backoff[min(i,len(backoff)-1)], left)); i+=1

import re as _re
GREET_RE=_re.compile(r'^(assalam\w*|asalam\w*|as-?salam\w*|salam\w*|salaam\w*|aoa|hello|hi|hey|good (morning|evening|afternoon))\b')
def is_greeting(txt):
    t=txt.strip().lower().rstrip('!.,؟?')
    if t.startswith('/start') or t.startswith('/help'): return True
    if t in GREETINGS: return True
    if t.startswith('السلام') or t.startswith('سلام') or t.startswith('ہیلو'): return True
    return bool(GREET_RE.match(t))

def main():
    c=httpx.Client(timeout=90)
    me=api(c,'getMe')
    if not me.get('ok'):
        print('getMe failed: '+str(me)[:200],flush=True); sys.exit(1)
    print('bot up as @'+me['result'].get('username','?'),flush=True)
    off=0
    while True:
        d=api(c,'getUpdates',params={'timeout':50,'offset':off},timeout=70)
        if not d.get('ok'):
            time.sleep(4); continue
        for u in d.get('result') or []:
            off=u['update_id']+1
            m=u.get('message') or u.get('edited_message') or {}
            chat=(m.get('chat') or {}).get('id')
            txt=(m.get('text') or '').strip()
            if chat is None: continue
            if not txt:
                send(c,chat,'I answer text questions only for now. Ask me a fiqh question and I will quote the book, volume and page.')
                continue
            if is_greeting(txt):
                send(c,chat,WELCOME); continue
            try: api(c,'sendChatAction',{'chat_id':chat,'action':'typing'})
            except Exception: pass
            d2=ask_engine(c,txt)
            if d2 is None:
                send(c,chat,'The engine is restarting. Please try again in a minute.')
                continue
            ans=(d2.get('answer') or '').strip()
            if not ans:
                err=d2.get('answer_error') or 'no answer returned'
                ans='I could not answer that one. '+str(err)[:200]+'\n\nTry asking in a different way, or ask about a different point.'
            send(c,chat,ans)

if __name__=='__main__':
    while True:
        try: main()
        except SystemExit: raise
        except Exception as e:
            print('restarting after '+str(e)[:200],flush=True); time.sleep(5)
