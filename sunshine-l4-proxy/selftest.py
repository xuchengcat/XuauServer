#!/usr/bin/env python3
"""Test an isolated copy of the production proxy with IPv4 echo backends.
Production configuration and xugame are never changed. Test listeners bind loopback.
"""
import json, socket, subprocess, tempfile, threading, time
from pathlib import Path
BASE=Path(__file__).resolve().parent
PORTS=[47984,47989,48010,47998,47999,48000]
TCP=set(PORTS[:3]); STOP=threading.Event(); sockets=[]

def backend(port):
    tcp=port in TCP
    s=socket.socket(socket.AF_INET,socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    s.bind(('127.0.0.1',port+1000));s.settimeout(.25);sockets.append(s)
    if tcp:s.listen()
    def serve():
        while not STOP.is_set():
            try:
                if tcp:
                    c,_=s.accept()
                    with c:
                        c.settimeout(2);data=c.recv(4096);c.sendall(str(port).encode()+b':'+data)
                else:
                    data,addr=s.recvfrom(4096)
                    for i in range(3):
                        s.sendto(str(port).encode()+b':'+str(i).encode()+b':'+data,addr)
                        time.sleep(.01)
            except socket.timeout:pass
            except OSError:
                if not STOP.is_set():raise
    threading.Thread(target=serve,daemon=True).start()

results=[]; name='sunshine-l4-selftest'
with tempfile.TemporaryDirectory(prefix='sunshine-l4-test-') as tmp:
    d=Path(tmp);d.chmod(0o755)
    conf=(BASE/'nginx.conf').read_text()
    for p in PORTS:
        conf=conf.replace(f'0.0.0.0:{p}',f'127.0.0.1:{p+2000}')
        conf=conf.replace(f'[::]:{p}',f'[::1]:{p+2000}')
        conf=conf.replace(f'192.168.2.2:{p}',f'127.0.0.1:{p+1000}')
        backend(p)
    f=d/'nginx.conf';f.write_text(conf);f.chmod(0o644)
    image=json.loads((BASE/'compose.yaml').read_text())['services']['proxy']['image']
    try:
        subprocess.run(['docker','run','--rm','-d','--name',name,'--network','host',
          '--user','1000:1000','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true',
          '--ulimit','nofile=16384:16384','--tmpfs','/tmp:rw,noexec,nosuid,size=16m',
          '-v',str(f)+':/etc/test.conf:ro','--entrypoint','/usr/sbin/nginx',image,
          '-e','/dev/stderr','-c','/etc/test.conf','-g','daemon off;'],check=True,capture_output=True)
        deadline=time.monotonic()+5
        while True:
            try:
                s=socket.create_connection(('127.0.0.1',PORTS[0]+2000),.2);s.close();break
            except OSError:
                if time.monotonic()>deadline:raise
                time.sleep(.1)
        for family,addr in [(socket.AF_INET,'127.0.0.1'),(socket.AF_INET6,'::1')]:
            for p in PORTS:
                tcp=p in TCP
                with socket.socket(family,socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM) as s:
                    s.settimeout(3);s.connect((addr,p+2000))
                    # Three requests over the same flow verify persistent UDP associations.
                    for n in range(3):
                        payload=f'selftest-{p}-{family}-{n}'.encode();s.sendall(payload)
                        expected=([str(p).encode()+b':'+payload] if tcp else
                          [str(p).encode()+b':'+str(i).encode()+b':'+payload for i in range(3)])
                        for e in expected:
                            got=s.recv(4096)
                            assert got==e,(p,family,got,e)
                        if tcp:break
                results.append({'ingress':'IPv4' if family==socket.AF_INET else 'IPv6',
                    'upstream':'IPv4','protocol':'TCP' if tcp else 'UDP','port':p,'result':'PASS'})
        print(json.dumps({'test':'isolated echo backends; not an actual Sunshine stream','results':results},indent=2))
    finally:
        subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        STOP.set()
        for s in sockets:s.close()
