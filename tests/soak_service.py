"""Soak an isolated read-only boot monitor without invoking Windows services."""
import json, os, sys, tempfile, subprocess, http.client, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import psutil

def run(seconds):
    with tempfile.TemporaryDirectory() as tmp:
        env={k:v for k,v in os.environ.items() if not k.startswith(('SERVERBYTE_', 'FROSTBYTE_', 'TRIGGER_'))}
        env['SERVERBYTE_DATA_DIR']=tmp
        proc=subprocess.Popen([sys.executable,'-u','-c',
            "import threading,server,sys; stop=threading.Event(); threading.Thread(target=lambda:(sys.stdin.readline(),stop.set()),daemon=True).start();server.main(['--port','0'], service_mode=True,stop_event=stop)"],
            env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE, text=True)
        try:
            address=proc.stdout.readline().strip().split()[-1]
            assert address.startswith('http://127.0.0.1:')
            port=int(address.split(':')[-1])
            monitor=psutil.Process(proc.pid)
            def request(route):
                conn=http.client.HTTPConnection('127.0.0.1',port,timeout=4)
                try:
                    conn.request('GET',route)
                    result=conn.getresponse()
                    assert result.status==200
                    item=json.loads(result.read())
                    if 'state' in route: assert item['readOnly'] and not item['services']
                finally:
                    conn.close()
            started=time.monotonic()
            readings=[]
            with ThreadPoolExecutor(max_workers=3) as pool:
                while time.monotonic()-started < seconds:
                    list(pool.map(request,('/api/state?view=dashboard','/api/history?days=5m','/api/state?view=pet')))
                    time.sleep(.5)
                    readings.append((monitor.memory_info().rss,monitor.num_threads()))
            base=readings[len(readings)//4][0]
            print('seconds',seconds,'requests',3*len(readings),'RSS delta after warmup',readings[-1][0]-base,'max threads',max(t for _,t in readings))
            assert readings[-1][0]-base < 32*1024*1024 and max(t for _,t in readings)<24
            proc.stdin.write('stop\n')
            proc.stdin.flush()
            assert proc.wait(timeout=10)==0
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(10)

if __name__=='__main__':
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 3600)
