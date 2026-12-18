#!/bin/bash
set -eu
mkdir -p /home/ubuntu/.ssh
echo "ADMIN_KEY" >> /home/ubuntu/.ssh/authorized_keys
if id ubuntu >/dev/null 2>&1; then chown -R ubuntu:ubuntu /home/ubuntu/.ssh; fi
umask 077
export DEBIAN_FRONTEND=noninteractive
echo cactus-install
apt-get -o Acquire::Retries=5 update -qq
apt-get -o Acquire::Retries=5 install -y docker.io docker-compose-v2 python3-boto3 >/var/log/cactus-install.log
systemctl enable --now docker
mkdir -p /opt/cactus
cd /opt/cactus
curl -fsSL --retry 5 https://storage.yandexcloud.net/cloud-certs/CA.pem -o ca.pem
chmod 644 ca.pem
cat >/usr/local/bin/cactus-release <<'PY'
#!/usr/bin/python3
import urllib.request,json,subprocess,pathlib,os,hashlib,tarfile,boto3,time
from pathlib import Path
os.umask(0o077)
def meta(path):
 return urllib.request.urlopen(urllib.request.Request('http://169.254.169.254/computeMetadata/v1/instance/'+path,headers={'Metadata-Flavor':'Google'}),timeout=5).read().decode().strip()
def deploy():
 version=meta('attributes/release')
 if not version or version=='none' or Path('active').exists() and Path('active').read_text()==version:return
 print('cactus-release',version,flush=True)
 iam=json.loads(meta('service-accounts/default/token'))['access_token']
 url='https://payload.lockbox.api.cloud.yandex.net/lockbox/v1/secrets/SECRET_ID/payload'
 entries=json.load(urllib.request.urlopen(urllib.request.Request(url,headers={'Authorization':'Bearer '+iam})))['entries']
 v={x['key']:x['textValue'] for x in entries}
 s=boto3.client('s3',region_name='ru-central1',endpoint_url='https://storage.yandexcloud.net',aws_access_key_id=v['api_id'],aws_secret_access_key=v['api_secret'])
 s.download_file('BUCKET_NAME','releases/'+version,'release.tar.gz')
 if hashlib.sha256(Path('release.tar.gz').read_bytes()).hexdigest()!=version:raise ValueError()
 with tarfile.open('release.tar.gz') as tar:tar.extractall(filter='data')
 for role in ['api','ml','video']:
  values=dict(PGHOST='DB_HOST',PGPORT='6432',PGDATABASE='cactus',PGUSER='cactus',PGSSLMODE='verify-full',PGSSLROOTCERT='/app/ca.pem',PGPASSWORD=v['PGPASSWORD'],BUCKET='BUCKET_NAME',AWS_ACCESS_KEY_ID=v[role+'_id'],AWS_SECRET_ACCESS_KEY=v[role+'_secret'])
  if role=='api':values['JWT_KEY']=v['JWT_KEY']
  Path(role+'.env').write_text(''.join(f'{k}={x}\n' for k,x in values.items()))
 Path('.env').write_text('REGISTRY=cr.yandex/REG_ID\nTAG='+version[:12]+'\n')
 def run(*args):
  subprocess.run(['docker','compose',*args],check=True)
 if Path('prepare.sh').exists():subprocess.run(['bash','prepare.sh'],check=True)
 run('build')
 run('run','--rm','api','python','common.py')
 run('up','-d','--no-build')
 print('cactus-running',flush=True)
 subprocess.run(['docker','login','--username','iam','--password-stdin','cr.yandex'],input=iam.encode(),check=True)
 try:run('push')
 finally:subprocess.run(['docker','logout','cr.yandex'])
 Path('active').write_text(version)
 print('cactus-ready',flush=True)
while True:
 try:deploy()
 except Exception as e:print('cactus-error',type(e).__name__,getattr(e,'code',''),flush=True)
 time.sleep(20)
PY
cat >/etc/systemd/system/cactus.service <<'UNIT'
[Unit]
After=docker.service network-online.target
[Service]
WorkingDirectory=/opt/cactus
ExecStart=/usr/bin/python3 -u /usr/local/bin/cactus-release
Restart=always
StandardOutput=journal+console
StandardError=journal+console
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now cactus
echo cactus-installed
