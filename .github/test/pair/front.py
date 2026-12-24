# TLS in front of the API: passes everything on with X-Forwarded-Proto, and notes who asks about a caller
import http.server,http.client,ssl
class H(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def do(self):
        b=self.rfile.read(int(self.headers.get('Content-Length') or 0)); c=http.client.HTTPConnection('127.0.0.1',21114,timeout=20)
        h={k:v for k,v in self.headers.items() if k.lower() not in('connection','content-length')}; h['X-Forwarded-Proto']='https'; h['X-Forwarded-For']=self.client_address[0]
        try: c.request(self.command,self.path,b or None,h); r=c.getresponse(); d=r.read(); st=r.status; hs=[(k,v) for k,v in r.getheaders() if k.lower() not in('content-length','connection','transfer-encoding')]
        except Exception as e: d=str(e).encode(); st=502; hs=[]
        if '/caller' in self.path: print(self.path.split('/')[-2:],st,'vouched' if b'"vouched":true' in d.replace(b' ',b'') else '',flush=True)
        self.send_response(st); [self.send_header(k,v) for k,v in hs]; self.send_header('Content-Length',str(len(d))); self.send_header('Connection','close'); self.end_headers()
        if self.command!='HEAD': self.wfile.write(d)
        self.close_connection=True
    do_GET=do_POST=do_PUT=do_HEAD=do_DELETE=do
    def log_message(self,*a): pass
s=http.server.ThreadingHTTPServer(('0.0.0.0',443),H); x=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); x.load_cert_chain('/srv/nd/front.crt','/srv/nd/front.key'); s.socket=x.wrap_socket(s.socket,server_side=True); s.serve_forever()
