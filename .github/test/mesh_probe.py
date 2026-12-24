"""Steps of the terminal and of a command, run in the agent's own engine on Windows (MeshAgent -exec), for a fault only its
engine shows. Prints what each gives; it fails nothing."""
import subprocess
import sys
from pathlib import Path

agent, out = sys.argv[1], Path(sys.argv[2])
STEPS = {
    "engine": "console.log(process.version, typeof getJSModule, require('win-virtual-terminal').supported, require('os').arch());process.exit();",
    "module": "console.log(getJSModule('win-virtual-terminal').length);process.exit();",
    "pseudo console here": "var t=require('win-virtual-terminal').Start(101,33);t.on('data',function(c){console.log('OUT '+JSON.stringify(c.toString()));});"
                           "setTimeout(function(){t.write('echo a%OS%b\\r');},1500);setTimeout(function(){process.exit();},5000);",
    "dispatcher": "var d=require('win-dispatcher').dispatch({modules:[{name:'win-virtual-terminal',script:getJSModule('win-virtual-terminal')}],launch:{module:'win-virtual-terminal',method:'Start',args:[101,33]}});"
                  "console.log('dispatched');d.on('connection',function(c){console.log('connected');global.c=c;c.on('data',function(b){console.log('OUT '+JSON.stringify(b.toString()));});"
                  "setTimeout(function(){c.write('echo a%OS%b\\r');},2000);});setTimeout(function(){console.log('invoke '+typeof d.invoke);process.exit();},12000);",
    "command": "var c=require('child_process').execFile(process.env.windir+'\\\\system32\\\\cmd.exe',['cmd'],{});c.stdout.on('data',function(b){console.log('OUT '+b.toString());});"
               "c.stderr.on('data',function(b){console.log('ERR '+b.toString());});c.on('exit',function(n){console.log('exit '+n);process.exit();});c.stdin.write('whoami\\r\\nexit\\r\\n');"
               "setTimeout(function(){console.log('timeout');process.exit();},8000);",
}


def step(name, command):
    try:
        got = subprocess.run(command, capture_output=True, timeout=40)
        text = f"exit {got.returncode}\n{got.stdout.decode('utf-8', 'replace')}{got.stderr.decode('utf-8', 'replace')}"
    except subprocess.TimeoutExpired as e:
        text = f"timeout\n{(e.stdout or b'').decode('utf-8', 'replace')}"
    block = f"== {name}\n{text[:3000]}\n"
    print(block, flush=True)
    with out.open("a", encoding="utf-8") as f:
        f.write(block)


for name, script in STEPS.items():
    step(name, [agent, "-exec", script])
