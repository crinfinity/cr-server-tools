#!/usr/bin/env python3
"""Root orchestrator; application/Git/Composer/npm/PHP commands run as site user.
Only wordpress-theme is supported in schema 1. No executable JSON/shell hooks.
"""
import argparse, contextlib, fcntl, grp, hashlib, json, os, pathlib, pwd, re
import secrets, shlex, shutil, subprocess, sys, tempfile, time, urllib.request, platform
P = pathlib.Path

class Stop(RuntimeError): pass

def atomic(path, data, mode=0o600):
    path=P(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.cr-write-',dir=path.parent)
    try:
        os.fchmod(fd,mode)
        with os.fdopen(fd,'w') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def load(path):
    try: return json.loads(P(path).read_text())
    except (ValueError,OSError) as e: raise Stop('Cannot read configuration/state: '+str(path)) from e

def safe_path(value):
    if not isinstance(value,str) or not re.fullmatch(r'/[A-Za-z0-9_./@:+-]+',value) or '..' in P(value).parts:
        raise Stop('Expected an absolute path without spaces or traversal.')
    return P(value)

def settings_valid(c, slug):
    allowed={'schema','kind','theme_slug','php_bin','source_dir','runtime_env_file','wp_cli','locale','timezone','permalink','realtime_target','service_control','allow_adopt','environment_overrides','secret_keys','private_directory_variables'}
    if not isinstance(c,dict) or set(c)-allowed: raise Stop('Unknown project setting; no shell hooks are accepted.')
    if c.get('schema')!=1 or c.get('kind')!='wordpress-theme': raise Stop('Only schema 1 / wordpress-theme is supported.')
    if not re.fullmatch(r'[a-zA-Z0-9_-]+',c.get('theme_slug','')) or c['theme_slug']!=slug:
        raise Stop('Theme slug must match the configured repository directory name.')
    for key in ('php_bin','source_dir','runtime_env_file','wp_cli'): safe_path(c[key])
    if not re.fullmatch(r'[a-z]{2,3}(?:_[A-Z]{2})?',c.get('locale','vi')): raise Stop('Invalid locale.')
    if not re.fullmatch(r'[A-Za-z0-9_+/-]+',c.get('timezone','Asia/Ho_Chi_Minh')): raise Stop('Invalid timezone.')
    if c.get('permalink','/%postname%/') not in ('/%postname%/','/index.php/%postname%/'): raise Stop('Unsupported permalink recipe.')
    if not re.fullmatch(r'[a-z0-9._-]*',c.get('realtime_target','')): raise Stop('Invalid realtime target.')
    for key in ('service_control','allow_adopt'):
        if key in c and not isinstance(c[key],bool): raise Stop('Expected boolean '+key)
    env=c.get('environment_overrides',{})
    if not isinstance(env,dict) or any(not re.fullmatch(r'[A-Z][A-Z0-9_]*',k) or not isinstance(v,str) or '\n' in v or '\r' in v or '\0' in v for k,v in env.items()): raise Stop('Invalid environment overrides.')
    for list_key in ('secret_keys','private_directory_variables'):
        names=c.get(list_key,[])
        if not isinstance(names,list) or any(not isinstance(k,str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*',k) for k in names): raise Stop('Invalid '+list_key)
    return c

class Project:
    def __init__(self,a):
        self.a=a
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]*',a.site_id): raise Stop('Invalid site ID.')
        self.user=pwd.getpwnam(a.web_user); self.uid=self.user.pw_uid; self.gid=self.user.pw_gid
        if self.uid==0: raise Stop('Application commands must not run as root.')
        self.site=safe_path(a.site_root); self.repo=safe_path(a.repo_dir)
        if self.repo.parent.resolve()!=self.site.resolve()/'wp-content/themes': raise Stop('Repository must be an immediate WordPress theme directory.')
        if not (self.site/'wp-load.php').is_file(): raise Stop('WordPress installation is missing.')
        if not re.fullmatch(r'[A-Za-z0-9.-]+',a.domain): raise Stop('Invalid website domain.')
        self.cfg=P(a.config_root)/'projects.d'/(a.site_id+'.json')
        self.state_dir=P(os.environ.get('CR_WEB_STATE_ROOT','/var/lib/cr-web'))/a.site_id
        self.home=P(self.user.pw_dir)/'.cr-web'/a.site_id
        self.shared=self.home/'shared'; self.releases=self.home/'releases'
        self.state={}; self.c={}; self.log=None
    def app(self,argv,cwd=None,capture=False,env=None,timeout=1800):
        cmd=['sudo','-H','-u',self.a.web_user,'--','env','WP_CLI_CONFIG_PATH=/dev/null','WP_CLI_CACHE_DIR='+str(self.home/'wp-cli-cache')]
        if env: cmd += [k+'='+v for k,v in env.items()]
        cmd+=list(map(str,argv))
        return self.run(cmd,cwd or self.site,capture,timeout)
    def run(self,argv,cwd=None,capture=False,timeout=120):
        p=subprocess.run(list(map(str,argv)),cwd=cwd or '/',text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=timeout)
        if self.log:
            with open(self.log,'a') as f: f.write(p.stdout)
        if p.returncode: raise Stop('Command failed ('+P(str(argv[0])).name+'); inspect the private step log: '+str(self.log or 'unavailable'))
        return p.stdout.strip() if capture else ''
    def note(self,text): print('[STEP] '+text,flush=True)
    def chown(self,path,mode): os.chown(path,self.uid,self.gid); os.chmod(path,mode)
    def save(self,**data):
        self.state.update(data); self.state['updated_at']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
        atomic(self.state_dir/'state.json',json.dumps(self.state,indent=2)+'\n')
    def wp(self,args,skip=True,capture=False):
        flags=['--path='+str(self.site),'--url=https://'+self.a.domain,'--no-color']
        if skip: flags+=['--skip-themes','--skip-plugins']
        wpconfig=self.home/'wp-cli.yml'
        if not wpconfig.exists():
            atomic(wpconfig,'apache_modules:\n  - mod_rewrite\n'); self.chown(wpconfig,0o600)
        return self.app([self.c['php_bin'],self.c['wp_cli']]+flags+args,capture=capture,env={'WP_CLI_CONFIG_PATH':str(wpconfig)})
    def ensure_wpcli(self):
        path=safe_path(self.c['wp_cli'])
        if path.is_file():
            self.app([self.c['php_bin'],path,'--version']); return
        self.note('Install verified WP-CLI 2.12.0 (tool-local PHAR; global PHP unchanged)')
        base='https://github.com/wp-cli/wp-cli/releases/download/v2.12.0/wp-cli-2.12.0.phar'
        def fetch(url,limit):
            with urllib.request.urlopen(url,timeout=60) as r:
                b=r.read(limit+1)
                if len(b)>limit: raise Stop('WP-CLI download exceeded size limit.')
                return b
        body=fetch(base,40*1024*1024); checksum=fetch(base+'.sha512',4096).decode().split()[0]
        if not re.fullmatch('[0-9a-fA-F]{128}',checksum) or hashlib.sha512(body).hexdigest()!=checksum.lower(): raise Stop('WP-CLI SHA-512 did not match the release checksum.')
        path.parent.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(prefix='.wp-cli-',dir=path.parent)
        try:
            os.fchmod(fd,0o644)
            with os.fdopen(fd,'wb') as f:f.write(body)
            os.replace(tmp,path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        self.app([self.c['php_bin'],path,'--version'])
    def configure(self,settings=None):
        if settings: c=load(settings)
        else:
            def ask(label,default): return input(label+' ['+default+']: ').strip() or default
            slug=self.repo.name
            c={'schema':1,'kind':'wordpress-theme','theme_slug':slug,
               'php_bin':ask('PHP CLI','/usr/local/lsws/lsphp83/bin/php'),
               'source_dir':ask('Private Git source',str(self.home/'build/source')),
               'runtime_env_file':str(self.shared/'.env'),
               'wp_cli':'/usr/local/share/cr-server-tools/wp-cli-2.12.0.phar',
               'locale':'vi','timezone':'Asia/Ho_Chi_Minh','permalink':'/%postname%/',
               'realtime_target':ask('Realtime target (empty = none)',''),
               'service_control':ask('ServiceControl timer? yes/no','no')=='yes','allow_adopt':False}
            if self.repo.exists() and not self.repo.is_symlink():
                c['allow_adopt']=ask('Adopt current theme into release workflow? yes/no','no')=='yes'
        settings_valid(c,self.repo.name)
        if self.cfg.exists() and not settings: print('[INFO] Existing project settings will be replaced; .env and data are retained.')
        atomic(self.cfg,json.dumps(c,indent=2)+'\n'); self.c=c
        self.save(configured=True,last_action='configure',phase='configured')
        print('[PASS] Project configured. Prepare builds privately; publish is a separate action.')
    def git_env(self):
        key=self.a.deploy_key or str(P(self.user.pw_dir)/'.ssh'/(self.a.site_id+'_deploy'))
        if not P(key).is_file(): raise Stop('Repository deploy key missing; use Advanced > Setup deploy key.')
        return {'GIT_SSH_COMMAND':shlex.join(['ssh','-i',key,'-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','BatchMode=yes'])}
    def prepare(self):
        self.save(last_action='prepare',phase='preparing')
        source=safe_path(self.c['source_dir']); php=safe_path(self.c['php_bin'])
        if not os.access(php,os.X_OK): raise Stop('Configured PHP CLI is not executable.')
        runtime=self.app([php,'-r','echo PHP_SAPI;'],capture=True)
        if runtime!='cli': raise Stop('Choose bin/php (CLI), not bin/lsphp.')
        env=self.git_env()
        self.note('Resolve clean Git source and remote commit')
        if not (source/'.git').exists():
            if source.exists(): raise Stop('Source path exists but is not a Git repository.')
            source.parent.mkdir(parents=True,exist_ok=True); self.chown(source.parent,0o700)
            if not self.a.repo_url or self.a.repo_url.startswith('-'): raise Stop('Repository URL is required.')
            self.app(['git','clone','--branch',self.a.branch,'--single-branch','--',self.a.repo_url,str(source)],env=env)
        status=self.app(['git','-C',source,'status','--porcelain','--untracked-files=all'],capture=True)
        if status: raise Stop('Source working tree is not clean; source is retained.')
        remote=self.app(['git','-C',source,'remote','get-url','origin'],capture=True)
        if self.a.repo_url and remote!=self.a.repo_url: raise Stop('Source remote does not match site profile.')
        self.app(['git','-C',source,'fetch','origin',self.a.branch],env=env)
        commit=self.app(['git','-C',source,'rev-parse','FETCH_HEAD'],capture=True)
        if not re.fullmatch('[0-9a-f]{40}',commit): raise Stop('Invalid source commit.')
        self.app(['git','-C',source,'merge-base','--is-ancestor','HEAD',commit])
        versions={'php':self.app([php,'-r','echo PHP_VERSION;'],capture=True),'node':self.app(['node','--version'],capture=True),'npm':self.app(['npm','--version'],capture=True),'arch':platform.machine()}
        if versions['node'].lstrip('v').split('.')[0]!=self.a.node_major or versions['npm'].split('.')[0]!=self.a.npm_major: raise Stop('Node/npm major does not match the site profile; no global runtime was changed.')
        recipe=hashlib.sha256(json.dumps({'settings':self.c,'runtimes':versions},sort_keys=True).encode()).hexdigest()[:10]
        dest=self.releases/(commit[:12]+'-'+recipe)
        receipt=self.state_dir/(dest.name+'.json')
        if receipt.exists() and dest.is_dir():
            saved=load(receipt)
            if saved.get('commit')==commit and saved.get('recipe')==recipe:
                self.verify_release(dest,commit,saved.get('artifacts'))
                self.save(prepared=str(dest),prepared_commit=commit,phase='prepared')
                print('[PASS] Verified prepared release reused: '+dest.name); return
        if dest.exists(): raise Stop('Incomplete release retained at '+str(dest)+'; inspect/remove only this incomplete build before retry.')
        self.releases.mkdir(parents=True,exist_ok=True); self.chown(self.releases,0o711)
        self.note('Create isolated release '+dest.name)
        self.app(['git','clone','--no-hardlinks','--no-checkout','--',source,dest])
        self.app(['git','-C',dest,'checkout','--detach',commit])
        self.app(['git','-C',dest,'remote','set-url','origin',self.a.repo_url or remote])
        try:
            manifest=dest/'.cr-web.json'
            if manifest.is_file():
                public=load(manifest)
                if not isinstance(public,dict) or set(public)-{'schema','kind','theme_slug'} or public.get('schema')!=1 or public.get('kind')!='wordpress-theme' or public.get('theme_slug')!=self.repo.name: raise Stop('Unsupported repository project manifest.')
            self.note('Composer platform checks and locked production dependencies')
            if not (dest/'composer.lock').is_file(): raise Stop('composer.lock is required.')
            composer=shutil.which('composer')
            if not composer: raise Stop('Composer is required; global runtime is not changed automatically.')
            for args in (['check-platform-reqs','--lock','--no-dev'],['install','--no-dev','--prefer-dist','--no-interaction','--no-progress','--no-scripts','--no-plugins']):
                self.app([php,composer]+args,cwd=dest)
            self.note('PHP syntax (application files; no WordPress boot)')
            for p in dest.rglob('*.php'):
                if any(v in p.relative_to(dest).parts for v in ('vendor','node_modules','.git')): continue
                self.app([php,'-l',p],cwd=dest)
            self.note('Locked frontend dependencies / audit / production build')
            self.app(['npm','ci','--no-fund'],cwd=dest)
            self.app(['npm','audit','--audit-level=high'],cwd=dest)
            self.app(['npm','run','build'],cwd=dest)
            self.verify_release(dest,commit)
            atomic(receipt,json.dumps({'commit':commit,'recipe':recipe,'release':str(dest),'runtimes':versions,'artifacts':self.artifact_hashes(dest)},indent=2)+'\n')
            self.save(prepared=str(dest),prepared_commit=commit,phase='prepared')
            print('[PASS] Release prepared. Website, active theme and database were not changed.')
        except Exception:
            # Keep logs and failed files, but avoid an ambiguous future cache hit.
            failed=dest.with_name(dest.name+'-failed-'+str(int(time.time())))
            os.rename(dest,failed)
            raise
    def artifact_hashes(self,dest):
        return {str(p.relative_to(dest)):hashlib.sha256(p.read_bytes()).hexdigest() for folder in (dest/'assets/dist',dest/'vendor') for p in sorted(folder.rglob('*')) if p.is_file()}
    def verify_release(self,dest,commit,expected_artifacts=None):
        if expected_artifacts is not None and self.artifact_hashes(dest)!=expected_artifacts: raise Stop('Prepared runtime artifacts changed; rebuild from Git.')
        actual=self.app(['git','-C',dest,'rev-parse','HEAD'],capture=True)
        if actual!=commit: raise Stop('Prepared release commit changed.')
        # Source must stay clean; dependencies/assets must be ignored by the project.
        if self.app(['git','-C',dest,'status','--porcelain','--untracked-files=all'],capture=True): raise Stop('Build changed tracked source or created unignored files.')
        manifest=dest/'assets/dist/.vite/manifest.json'
        if not manifest.is_file(): raise Stop('Vite manifest missing.')
        tree=load(manifest)
        if not isinstance(tree,dict) or not tree: raise Stop('Vite manifest is empty.')
        root=manifest.parent.parent.resolve()
        for entry in tree.values():
            if not isinstance(entry,dict): raise Stop('Invalid Vite manifest entry.')
            for name in [entry.get('file')]+entry.get('css',[])+entry.get('assets',[]):
                if name is None: continue
                if not isinstance(name,str): raise Stop('Invalid manifest reference.')
                target=(root/name).resolve()
                if not target.is_relative_to(root) or not target.is_file(): raise Stop('Missing/escaping Vite asset.')
    def runtime_env(self):
        path=safe_path(self.c['runtime_env_file'])
        if path.is_file(): return path
        emails=json.loads(self.wp(['user','list','--role=administrator','--field=user_email','--format=json'],capture=True))
        if not emails or any(not isinstance(x,str) or not re.fullmatch(r'[^\s\x00-\x1f\'"=,]+@[^\s\x00-\x1f\'"=,]+',x) for x in emails): raise Stop('Existing administrator email is required for CR_EMAILS.')
        self.shared.mkdir(parents=True,exist_ok=True); self.chown(self.shared,0o700)
        values={k:secrets.token_hex(32) for k in self.c.get('secret_keys',['CR_SECRET_KEY'])}
        values['CR_EMAILS']=','.join(emails)
        for k in self.c.get('private_directory_variables',[]):
            folder=self.shared/k.lower();folder.mkdir(parents=True,exist_ok=True);self.chown(folder,0o700);values[k]=str(folder)
        values.update(self.c.get('environment_overrides',{}))
        self.shared.mkdir(parents=True,exist_ok=True); self.chown(self.shared,0o700)
        if path.parent!=self.shared: raise Stop('New .env must be in this project shared directory; existing files elsewhere may be reused.')
        # Single-quote Dotenv strings; escape only literal quote/backslash.
        data=''.join(k+"='"+v.replace('\\','\\\\').replace("'","\\'")+"'\n" for k,v in values.items())
        atomic(path,data); self.chown(path,0o600)
        return path
    def private_rules(self):
        path=self.site/'.htaccess'; text=path.read_text() if path.exists() else ''
        begin='# BEGIN CR Web private files'; end='# END CR Web private files'
        block=begin+'\n<IfModule mod_rewrite.c>\nRewriteEngine On\nRewriteRule (^|/)\\.(?!well-known(?:/|$)) - [F,L,NC]\nRewriteRule ^wp-content/themes/'+self.repo.name+'/(vendor|node_modules|tests|docs)(/|$) - [F,L,NC]\n</IfModule>\n'+end+'\n'
        if begin in text:
            if end not in text: raise Stop('Incomplete private-file rule block; inspect .htaccess.')
            text=re.sub(re.escape(begin)+r'.*?'+re.escape(end)+r'\n?',lambda _:block,text,flags=re.S)
        else: text=block+'\n'+text
        atomic(path,text,0o644); self.chown(path,0o644)
        control=shutil.which('lswsctrl') or '/usr/local/lsws/bin/lswsctrl'
        if P(control).is_file(): self.run([control,'reload'])
        probe=self.site/('.cr-web-private-'+secrets.token_hex(8)); probe.write_text('CR Web private probe'); self.chown(probe,0o644)
        try:
            code=self.run(['curl','--noproxy','*','--silent','--output','/dev/null','--write-out','%{http_code}','--connect-timeout','5','--max-time','15','--resolve',self.a.domain+':443:127.0.0.1','https://'+self.a.domain+'/'+probe.name],capture=True)
            if code!='403': raise Stop('Private-file protection did not return HTTP 403. Publish stopped.')
        finally: probe.unlink(missing_ok=True)
    def ensure_cli_bootstrap(self):
        # PHP __DIR__ resolves the theme symlink into this private release tree.
        # Existing application CLIs find wp-load.php by walking their parents.
        # One site-scoped alias supports all releases without copying WP/config.
        target=(self.site/'wp-load.php').resolve(strict=True)
        self.releases.mkdir(parents=True,exist_ok=True); self.chown(self.releases,0o711)
        link=self.releases/'wp-load.php'
        if link.is_symlink():
            if link.resolve(strict=True)!=target: raise Stop('CLI bootstrap alias belongs to a different WordPress installation.')
        elif link.exists(): raise Stop('A non-managed CLI bootstrap file exists; it was retained.')
        else: link.symlink_to(target)
        print('[PASS] Private release CLI bootstrap resolves to this WordPress installation.')

    def switch(self,target):
        tmp=self.repo.parent/('.cr-web-link-'+secrets.token_hex(6))
        os.symlink(str(target),tmp); os.replace(tmp,self.repo)
    def reload_workers(self):
        target=self.c.get('realtime_target','')
        if target: self.run(['cr-realtime','workers','restart',target,'--yes'],timeout=90)
    def publish(self):
        self.save(last_action='publish',phase='publishing')
        dest=P(self.state.get('prepared','/nonexistent')); commit=self.state.get('prepared_commit','')
        if dest.parent!=self.releases or not dest.is_dir(): raise Stop('Prepare a release first.')
        receipt=load(self.state_dir/(dest.name+'.json'))
        if not receipt.get('artifacts'): raise Stop('Prepared artifact receipt is missing.')
        self.verify_release(dest,commit,receipt['artifacts']); self.ensure_wpcli()
        env=self.runtime_env(); self.ensure_cli_bootstrap()
        linked=dest/'.env'
        if linked.exists() and not linked.is_symlink(): raise Stop('Release unexpectedly contains a physical .env.')
        linked.unlink(missing_ok=True); linked.symlink_to(env)
        self.note('Enable private-file protection and verify origin HTTP 403')
        self.private_rules()
        previous_theme=self.wp(['option','get','stylesheet'],capture=True)
        previous=self.repo.resolve() if self.repo.exists() else None
        if self.repo.exists() and not self.repo.is_symlink():
            if not self.c.get('allow_adopt'): raise Stop('Existing theme directory requires explicit allow_adopt in project settings.')
            if not (self.repo/'.git').exists(): raise Stop('Existing directory is not a Git theme; adoption refused.')
            adopted=self.home/('adopted-'+str(int(time.time())))
            os.rename(self.repo,adopted); previous=adopted
        self.note('Publish prepared theme and run WordPress setup as '+self.a.web_user)
        self.switch(dest)
        try:
            self.wp(['theme','activate',self.repo.name])
            if not self.state.get('published'):
                locale=self.c.get('locale','vi')
                self.wp(['language','core','install',locale,'--activate'])
                self.wp(['option','update','timezone_string',self.c.get('timezone','Asia/Ho_Chi_Minh')])
                self.wp(['rewrite','structure',self.c.get('permalink','/%postname%/'),'--hard'])
                self.wp(['rewrite','flush','--hard'])
            control=P('/usr/local/lsws/bin/lswsctrl')
            if control.is_file(): self.run([control,'reload'])
            # App autoload/config is checked with the active theme, not --skip-themes.
            self.wp(['eval','echo "CR_WEB_THEME_BOOT_OK";'],skip=False,capture=True)
            self.health(); self.reload_workers()
        except Exception:
            if previous:
                self.switch(previous)
                control=P('/usr/local/lsws/bin/lswsctrl')
                if control.is_file(): self.run([control,'reload'])
                try: self.reload_workers()
                except Exception: print('[WARN] Previous code restored; worker recovery needs inspection.')
            else:
                self.repo.unlink(missing_ok=True)
            self.wp(['theme','activate',previous_theme])
            self.save(phase='publish_failed',recovered_code=str(previous or 'default-theme'))
            raise
        self.save(previous=str(previous) if previous and previous!=dest else self.state.get('previous',''),published=str(dest),published_commit=commit,phase='published')
        print('[PASS] Website published and HTTP health passed. Business setup / App acceptance are separate.')
    def health(self):
        active=self.wp(['option','get','stylesheet'],capture=True)
        if active!=self.repo.name: raise Stop('WordPress active theme does not match this project.')
        code=self.run(['curl','--noproxy','*','--silent','--output','/dev/null','--write-out','%{http_code}','--connect-timeout','5','--max-time','15','https://'+self.a.domain+'/'],capture=True)
        if code!='200': raise Stop('Website HTTP health failed (HTTP '+code+').')
        print('[PASS] Active theme and HTTPS HTTP 200.')
    def rollback(self):
        prev=P(self.state.get('previous','/nonexistent'))
        if not prev.is_dir() or not prev.is_relative_to(self.home): raise Stop('No previous managed release is available.')
        current=self.repo.resolve(); self.switch(prev)
        control=P('/usr/local/lsws/bin/lswsctrl')
        if control.is_file(): self.run([control,'reload'])
        try: self.health(); self.reload_workers()
        except Exception: self.switch(current); raise
        commit=self.app(['git','-C',prev,'rev-parse','HEAD'],capture=True)
        self.save(previous=str(current),published=str(prev),published_commit=commit,phase='rolled_back',last_action='rollback')
        print('[PASS] Previous code selected. Database, uploads and shared .env are retained.')
    def jobs(self,action):
        if not self.c.get('service_control'): print('[INFO] No ServiceControl job configured for this website.'); return
        name='cr-web-'+self.a.site_id+'-service-control'
        entry=self.repo/'functions/modules/service-control/cli.php'
        if action=='jobs-status':
            p=subprocess.run(['systemctl','is-active',name+'.timer'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=10)
            print('[INFO] ServiceControl timer: '+(p.stdout.strip() or 'not installed'))
            result=subprocess.run(['systemctl','show',name+'.service','--property=Result,ExecMainStatus,ExecMainStartTimestamp','--no-pager'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=10)
            fields=dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)
            if not fields.get('ExecMainStartTimestamp'):
                print('[INFO] Last ServiceControl tick: not recorded yet')
            else:
                ok=fields.get('Result')=='success' and fields.get('ExecMainStatus')=='0'
                print(('[PASS]' if ok else '[WARN]')+' Last ServiceControl tick: '+fields.get('Result','unknown')+' / exit '+fields.get('ExecMainStatus','unknown'))
            return
        if action=='jobs-log':
            out=self.run(['journalctl','-u',name+'.service','-n','15','--no-pager'],capture=True); print(out); return
        if action!='jobs-install': raise Stop('Unknown scheduled job action.')
        self.ensure_cli_bootstrap()
        if not entry.is_file(): raise Stop('ServiceControl entrypoint is missing; publish the theme first.')
        service='[Unit]\nDescription=ServiceControl due-check / '+self.a.site_id+'\nAfter=network-online.target\n\n[Service]\nType=oneshot\nUser='+self.a.web_user+'\nGroup='+grp.getgrgid(self.gid).gr_name+'\nWorkingDirectory='+str(self.repo)+'\nEnvironment=CR_QR_ORDERS_SITE_URL=https://'+self.a.domain+'\nExecStart='+self.c['php_bin']+' '+str(entry)+' --tick\nTimeoutStartSec=90\nNoNewPrivileges=true\n'
        timer='[Unit]\nDescription=ServiceControl schedule / '+self.a.site_id+'\n\n[Timer]\nOnBootSec=60\nOnUnitInactiveSec=60\nAccuracySec=1\nUnit='+name+'.service\n\n[Install]\nWantedBy=timers.target\n'
        for suffix,data in (('service',service),('timer',timer)):
            path=P('/etc/systemd/system')/(name+'.'+suffix)
            if path.exists() and 'ServiceControl ' not in path.read_text(): raise Stop('Unit name belongs to an unmanaged service.')
            atomic(path,data,0o644)
        self.run(['systemctl','daemon-reload']); self.run(['systemctl','enable','--now',name+'.timer'])
        print('[PASS] ServiceControl checks approximately every 60 seconds; Central heartbeat remains due-driven.')
    def execute(self,action):
        self.state_dir.mkdir(parents=True,exist_ok=True); os.chmod(self.state_dir,0o700)
        self.home.mkdir(parents=True,exist_ok=True); self.chown(self.home,0o711)
        with open(self.state_dir/'operation.lock','a') as f:
            try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise Stop('Another operation is running for this website.')
            statefile=self.state_dir/'state.json'
            self.state=load(statefile) if statefile.exists() else {}
            self.log=self.state_dir/('step-'+time.strftime('%Y%m%d-%H%M%S')+'.log')
            atomic(self.log,'')
            if action=='configure': return self.configure(self.a.settings)
            if not self.cfg.exists(): raise Stop('Configure this project first. Existing legacy deployment remains available under Advanced tools.')
            self.c=settings_valid(load(self.cfg),self.repo.name)
            if action=='resume': action=self.state.get('last_action','status')
            if action=='configure': action='status'
            if action=='status':
                print(json.dumps({k:v for k,v in self.state.items() if k!='environment_overrides'},indent=2)); return
            if action=='deploy':
                self.prepare(); return self.publish()
            if action=='cli-bootstrap': return self.ensure_cli_bootstrap()
            if action=='realtime':
                target=self.c.get('realtime_target','')
                if not target: print('[INFO] No realtime target linked. Configure it after Store activation.'); return
                return subprocess.run(['cr-realtime','menu',target],check=True)
            if action.startswith('jobs-'): return self.jobs(action)
            if action not in ('prepare','publish','health','rollback'): raise Stop('Unknown project action.')
            return getattr(self,action)()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action')
    for name in ('site-id','site-root','web-user','repo-dir','repo-url','branch','domain','deploy-key','config-root'):p.add_argument('--'+name,required=True)
    p.add_argument('--settings');p.add_argument('--node-major',default='22');p.add_argument('--npm-major',default='10');a=p.parse_args()
    if os.geteuid()!=0: raise Stop('Project operations require root; application commands are delegated to the website user.')
    Project(a).execute(a.action)
if __name__=='__main__':
    try: main()
    except (Stop,subprocess.SubprocessError,OSError,KeyError,EOFError) as e:
        print('[STOP] '+str(e),file=sys.stderr);sys.exit(1)
