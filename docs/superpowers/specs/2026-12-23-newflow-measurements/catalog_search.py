# Throwaway measurement 2: better ranking, checked on a second set of queries written before the first run of this version.
import sys,re,glob,os,sqlite3,time
root=sys.argv[1]
def parse(p):
    t=open(p,encoding='utf-8',errors='replace').read()
    m=re.match(r'\ufeff?---\s*\n(.*?)\n---\s*\n?(.*)',t,re.S)
    f,b=(m.group(1),m.group(2)) if m else ('',t)
    d=re.search(r'^description:\s*[>|]?-?\s*(.*(?:\n[ \t]+.*)*)',f,re.M)
    d=re.sub(r'\s+',' ',d.group(1)).strip(' "\'') if d else ''
    return d or ' '.join(re.findall(r'^#{1,3}\s+(.*)$',b,re.M))[:200],b
rows=[]
for kind,pat in (('agent','agents/*.md'),('skill','skills/*/SKILL.md'),('command','commands/*.md'),('rule','rules/**/*.md')):
    for p in glob.glob(os.path.join(root,pat),recursive=True):
        n=os.path.basename(os.path.dirname(p)) if kind=='skill' else os.path.relpath(p,os.path.join(root,kind+'s')).replace(os.sep,'/')[:-3]
        d,b=parse(p); rows.append((kind,n,re.sub(r'[-_/]',' ',n),d,b))
db=sqlite3.connect(':memory:')
db.execute("create virtual table c using fts5(kind unindexed,name unindexed,words,description,body,tokenize='porter unicode61')")
db.executemany('insert into c values(?,?,?,?,?)',rows)
STOP=set('a an the of to for in on and or is are with my our this that it be do does not how from when into between how good these new check'.split())
def find(q,k=5):
    w=list(dict.fromkeys(x for x in re.findall(r'[a-z0-9+#]+',q.lower()) if x not in STOP))
    s={}
    for x in w:                      # one search per word, so documents covering more of the request win
        for i,kind,n,d,r in db.execute("select rowid,kind,name,description,bm25(c,0,0,10,5,1) from c where c match ?",('"%s"'%x,)):
            e=s.setdefault(i,[kind,n,d,0.0,0]); e[3]+=-r; e[4]+=1
    W={'agent':1.25,'skill':1.0,'command':.6,'rule':.5}
    return sorted(s.values(),key=lambda e:-e[3]*W[e[0]]*(e[4]/len(w)))[:k]
A=[('review python code',{'python-reviewer'}),('typescript build error fix',{'build-error-resolver','react-build-resolver'}),('write end to end browser tests',{'e2e-runner','e2e-testing','e2e'}),('slow postgres query and schema review',{'database-reviewer','postgres-patterns'}),('security audit of login code',{'security-reviewer','security-review','security-scan'}),('remove dead code',{'refactor-cleaner','refactor-clean'}),('api contract between frontend and backend',{'contract-first'}),('kotlin gradle build fails',{'kotlin-build-resolver','kotlin-build','gradle-build'}),('accessibility check of a page',{'a11y-architect','accessibility'}),('plan a large feature',{'planner','plan','feature-dev'}),('flutter widget review',{'flutter-reviewer','flutter-review','flutter-dart-code-review'}),('improve search engine ranking of site',{'seo-specialist','seo'}),('django migration conflict',{'django-build-resolver','django-reviewer','database-migrations'}),('page is slow, optimise performance',{'performance-optimizer','react-performance'}),('docker compose for local development',{'docker-patterns'}),('errors are swallowed silently',{'silent-failure-hunter'}),('test driven development workflow',{'tdd-guide','tdd-workflow','tdd'}),('rust borrow checker compile error',{'rust-build-resolver','rust-build'}),('update documentation after change',{'doc-updater','update-docs'}),('design a rest api',{'api-design'})]
B=[('review go code for concurrency bugs',{'go-reviewer','golang-patterns'}),('swift app does not compile',{'swift-build-resolver'}),('check sql injection and leaked secrets',{'security-reviewer','security-review','security-scan'}),('split work into steps before coding',{'planner','blueprint','plan','plan-orchestrate'}),('vue component review',{'vue-reviewer','vue-review'}),('c++ linker error',{'cpp-build-resolver','cpp-build'}),('pytorch tensor shape mismatch crash',{'pytorch-build-resolver'}),('simplify recently changed code',{'code-simplifier'}),('look up library documentation',{'docs-lookup','documentation-lookup'}),('java spring boot review',{'java-reviewer','springboot-patterns','springboot-verification'}),('are code comments accurate',{'comment-analyzer'}),('commit messages convention',{'commit-reviewer','conventional-commit-review'}),('laravel tests',{'laravel-tdd','laravel-verification'}),('choose architecture for a system',{'architect','code-architect','architecture-decision-records'}),('deployment pipeline with rollback',{'deployment-patterns'}),('nestjs module structure',{'nestjs-patterns'}),('react hooks review',{'react-reviewer','react-review','react-patterns'}),('test coverage quality of a pull request',{'pr-test-analyzer'}),('type design and invariants',{'type-design-analyzer'}),('image layout shift on web page',{'performance-optimizer','react-performance','web/performance'})]
for label,T in (('set A (tuned on)',A),('set B (new)',B)):
    h3=h5=0; c=[]; t0=time.perf_counter()
    for q,e in T:
        r=find(q); n=[x[1] for x in r]; h3+=bool(e&set(n[:3])); h5+=bool(e&set(n)); c.append(sum(len(f'{x[0]} {x[1]}: {x[2][:110]}\n') for x in r))
        if not e&set(n): print('  MISS',q,'->',n)
    print(label,'| top3',h3,'/',len(T),'| top5',h5,'/',len(T),'| ms',round((time.perf_counter()-t0)*1000/len(T),1),'| tokens per answer ~',round(sum(c)/len(c)/4))
names=lambda k:' '.join(r[1] for r in rows if r[0]==k)
print('full list of names, tokens ~ agents',round(len(names('agent'))/4),'skills',round(len(names('skill'))/4))
