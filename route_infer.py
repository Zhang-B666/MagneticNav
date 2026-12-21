"""Bounded numerical interpretation of Python syntax. Never import or compile a submitted file."""
import ast
import math
import operator as op
import time
import numpy as np

class Indeterminate(ValueError): pass
class Returned(Exception): pass

BINARY={ast.Add:op.add,ast.Sub:op.sub,ast.Mult:op.mul,ast.Div:op.truediv,ast.FloorDiv:op.floordiv,ast.Mod:op.mod,ast.Pow:op.pow}
COMPARE={ast.Lt:op.lt,ast.LtE:op.le,ast.Gt:op.gt,ast.GtE:op.ge,ast.Eq:op.eq,ast.NotEq:op.ne}
MATH={k:getattr(math,k) for k in ('sin','cos','tan','atan2','radians','degrees','sqrt','hypot','ceil','floor','fabs')}
SIMPLE={'abs':abs,'int':int,'float':float,'round':round,'len':len,'min':min,'max':max,'sum':sum,'bool':bool}

def entry(tree,cls,name):
    scope=tree.body
    if cls:
        scope=next(n.body for n in scope if isinstance(n,ast.ClassDef) and n.name==cls)
    options=[n for n in scope if isinstance(n,ast.FunctionDef) and n.name==name]
    if len(options)!=1:raise Indeterminate('入口缺失或存在同名定义')
    return options[0]

def evidence(fn,src):
    nodes=list(ast.walk(fn))
    calls=list(dict.fromkeys(ast.unparse(n.func)[:64] for n in nodes if isinstance(n,ast.Call)))[:18]
    keys=list(dict.fromkeys(n.slice.value[:60] for n in nodes if isinstance(n,ast.Subscript) and
              isinstance(n.slice,ast.Constant) and type(n.slice.value) is str))[:20]
    doc=ast.get_docstring(fn,clean=True) or ''
    returns=[n.lineno for n in nodes if isinstance(n,ast.Return)]
    formulas=[dict(line=n.lineno,expr=ast.unparse(n)[:180]) for n in nodes
              if isinstance(n,(ast.Return,ast.IfExp,ast.AugAssign)) or
              (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr in ('append','extend'))]
    formulas.sort(key=lambda row:row['line'])
    # Preserve source order and expressions. This is a list of source sites,
    # never an assertion that every branch would execute.
    sites=[]
    for n in sorted(nodes,key=lambda n:getattr(n,'lineno',0)):
        if isinstance(n,ast.For):kind,value='遍历',ast.unparse(n.target)+' in '+ast.unparse(n.iter)
        elif isinstance(n,ast.While):kind,value='循环条件',ast.unparse(n.test)
        elif isinstance(n,(ast.If,ast.IfExp)):kind,value='分支条件',ast.unparse(n.test)
        elif isinstance(n,ast.Return):kind,value='返回',ast.unparse(n.value) if n.value else 'None'
        elif isinstance(n,ast.Raise):kind,value='抛出异常',ast.unparse(n)
        elif isinstance(n,ast.Assign) and isinstance(n.value,ast.Call):kind,value='计算',ast.unparse(n)
        elif isinstance(n,ast.Expr) and isinstance(n.value,ast.Call):kind,value='调用',ast.unparse(n.value)
        else:continue
        sites.append(dict(line=n.lineno,kind=kind,expression=value[:130]))
        if len(sites)>=60:break
    return dict(sites=sites,start=fn.lineno,end=fn.end_lineno,doc=doc[:320],calls=calls,keys=keys,
                loops=sum(isinstance(n,(ast.For,ast.While,ast.comprehension)) for n in nodes),
                branches=sum(isinstance(n,(ast.If,ast.IfExp)) for n in nodes),returns=returns,
                formulas=formulas[:10],signature=fn.name+'('+ast.unparse(fn.args)[:260]+')')

class Numeric:
    """Small value domain, no Python object access, I/O, dynamic calls or arbitrary imports."""
    def __init__(self,tree):
        self.scope={}
        self.functions={}
        self.alias={}
        self.steps=0
        self.depth=0
        self.lines=set()
        self.started=time.monotonic()
        self.location=1
        self.tree=tree
        self.units=0

    def tick(self,node):
        self.steps+=1
        self.location=getattr(node,'lineno',self.location)
        if self.steps>60000 or time.monotonic()-self.started>1.5:
            raise Indeterminate('达到静态分析预算，无法确定全部航点')

    def consume(self,n):
        self.units+=n
        if self.units>120000:raise Indeterminate('中间序列超过分析预算')

    def check(self,x):
        if isinstance(x,np.generic):x=x.item()
        if type(x) in (int,float) and (not math.isfinite(x) or abs(x)>1e15):raise Indeterminate('数值超出分析范围')
        if type(x) is str and len(x)>512:raise Indeterminate('文本超出分析范围')
        if isinstance(x,(list,tuple,dict,range)) and len(x)>4096:raise Indeterminate('序列超过 4096 项')
        if type(x) is complex:raise Indeterminate('不支持复数')
        return x

    def prepare(self):
        for n in self.tree.body:
            self.tick(n)
            if isinstance(n,ast.FunctionDef):
                if n.decorator_list or n.name in self.functions:raise Indeterminate('装饰器或同名函数需要运行环境')
                self.functions[n.name]=n
            elif isinstance(n,(ast.Import,ast.ImportFrom)):
                if isinstance(n,ast.ImportFrom) and n.module=='__future__':continue
                for item in n.names:
                    mod=n.module if isinstance(n,ast.ImportFrom) else item.name
                    if mod not in ('math','numpy') or item.name=='*' or getattr(n,'level',0):
                        raise Indeterminate('涉及外部模块 '+str(mod)+'，仅提供静态结构')
                    self.alias[item.asname or item.name]=mod+('.'+item.name if isinstance(n,ast.ImportFrom) else '')
            elif isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant):continue
            elif isinstance(n,ast.If) and ast.unparse(n.test)=="__name__ == '__main__'" and not n.orelse:continue
            elif isinstance(n,(ast.Assign,ast.AnnAssign)):self.statement(n,self.scope)
            else:raise Indeterminate('模块含有需要运行环境的定义或操作')

    def invoke(self,fn,args,kw):
        if self.depth>8:raise Indeterminate('函数调用过深')
        if fn.args.vararg or fn.args.kwarg:raise Indeterminate('可变参数需要运行时确认')
        params=fn.args.posonlyargs+fn.args.args
        defaults=[None]*(len(params)-len(fn.args.defaults))+fn.args.defaults+fn.args.kw_defaults
        if len(args)>len(params):raise Indeterminate('位置参数数量不匹配')
        local={}
        kw=dict(kw)
        for i,(p,d) in enumerate(zip(params+fn.args.kwonlyargs,defaults)):
            if i<len(args):v=args[i]
            elif p.arg in kw:v=kw.pop(p.arg)
            elif d is not None:v=self.val(d,self.scope)
            else:raise Indeterminate('未提供 '+p.arg)
            local[p.arg]=v
        if kw:raise Indeterminate('参数与入口不匹配')
        self.depth+=1
        try:self.block(fn.body,local)
        except Returned as r:return r.args[0]
        finally:self.depth-=1
        raise Indeterminate('此分支未返回航点')

    def bind(self,target,x,env):
        if isinstance(target,ast.Name):
            env[target.id]=self.check(x)
        elif isinstance(target,(ast.Tuple,ast.List)):
            items=list(x)
            self.consume(len(items))
            star=next((i for i,t in enumerate(target.elts) if isinstance(t,ast.Starred)),None)
            if star is not None:
                size=len(items)-len(target.elts)+1
                if size<0:raise Indeterminate('解包数量不足')
                items[star:star+size]=[items[star:star+size]]
            if len(items)!=len(target.elts):raise Indeterminate('解包数量不匹配')
            for t,v in zip(target.elts,items):self.bind(t.value if isinstance(t,ast.Starred) else t,v,env)
        else:raise Indeterminate('不支持间接写入')

    def block(self,body,env):
        for n in body:self.statement(n,env)

    def statement(self,n,env):
        self.tick(n)
        self.lines.add(n.lineno)
        v=lambda a:self.val(a,env)
        if isinstance(n,ast.Return):raise Returned(v(n.value))
        if isinstance(n,ast.Assign):
            value=v(n.value)
            for target in n.targets:self.bind(target,value,env)
        elif isinstance(n,ast.AnnAssign):self.bind(n.target,v(n.value),env)
        elif isinstance(n,ast.AugAssign) and isinstance(n.target,ast.Name):
            self.bind(n.target,self.binary(n.op,v(n.target),v(n.value)),env)
        elif isinstance(n,ast.Expr):
            if not isinstance(n.value,ast.Constant):v(n.value)
        elif isinstance(n,ast.If):self.block(n.body if v(n.test) else n.orelse,env)
        elif isinstance(n,ast.For):
            for item in v(n.iter):
                self.tick(n)
                self.bind(n.target,item,env)
                self.block(n.body,env)
            self.block(n.orelse,env)
        elif isinstance(n,ast.While):
            while v(n.test):self.block(n.body,env)
            self.block(n.orelse,env)
        elif isinstance(n,ast.Raise):raise Indeterminate('此输入分支会抛出异常，未得到航点')
        elif not isinstance(n,ast.Pass):raise Indeterminate('暂不支持语句 '+type(n).__name__)

    def binary(self,k,a,b):
        if type(a) not in (int,float,bool) or type(b) not in (int,float,bool) or type(k) not in BINARY:
            raise Indeterminate('仅支持标量算术')
        if isinstance(k,ast.Pow) and abs(b)>12:raise Indeterminate('幂次超出预算')
        return self.check(BINARY[type(k)](a,b))

    def path(self,n,env):
        if isinstance(n,ast.Name) and n.id not in env and n.id not in self.scope:return self.alias.get(n.id,n.id)
        if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id in self.alias and n.value.id not in env and n.value.id not in self.scope:
            return self.alias[n.value.id]+'.'+n.attr
        return ''

    def val(self,n,env):
        self.tick(n)
        v=lambda a:self.val(a,env)
        if isinstance(n,ast.Constant):return self.check(n.value)
        if isinstance(n,ast.Name):
            if n.id in env:return env[n.id]
            if n.id in self.scope:return self.scope[n.id]
        if isinstance(n,(ast.Name,ast.Attribute)):
            p=self.path(n,env)
            if p in ('math.pi','numpy.pi','math.tau','math.e','numpy.e'):return getattr(math,p.split('.')[1])
            raise Indeterminate('无法静态确定 '+ast.unparse(n)[:80])
        if isinstance(n,(ast.List,ast.Tuple)):
            self.consume(len(n.elts))
            return self.check((list if isinstance(n,ast.List) else tuple)(v(i) for i in n.elts))
        if isinstance(n,ast.Dict):return self.check({v(k):v(x) for k,x in zip(n.keys,n.values)})
        if isinstance(n,ast.Slice):return slice(*(v(a) if a else None for a in (n.lower,n.upper,n.step)))
        if isinstance(n,ast.Subscript):
            base,idx=v(n.value),v(n.slice)
            if isinstance(base,np.ndarray) and not isinstance(idx,(int,slice,np.integer)):raise Indeterminate('不支持高级索引')
            if isinstance(idx,slice):self.consume(len(base))
            return self.check(base[idx])
        if isinstance(n,ast.IfExp):return v(n.body if v(n.test) else n.orelse)
        if isinstance(n,ast.BinOp):return self.binary(n.op,v(n.left),v(n.right))
        if isinstance(n,ast.UnaryOp):
            a=v(n.operand)
            if isinstance(n.op,ast.Not):return not a
            if type(a) in (float,int) and isinstance(n.op,(ast.USub,ast.UAdd)):return -a if isinstance(n.op,ast.USub) else a
        if isinstance(n,ast.BoolOp):
            for part in n.values:
                val=v(part)
                if bool(val)==isinstance(n.op,ast.Or):break
            return val
        if isinstance(n,ast.Compare):
            a=v(n.left)
            for kind,bnode in zip(n.ops,n.comparators):
                b=v(bnode)
                if type(kind) not in COMPARE or not all(type(x) in (int,float,str,bool) for x in (a,b)):raise Indeterminate('条件依赖动态对象')
                if not COMPARE[type(kind)](a,b):return False
                a=b
            return True
        if isinstance(n,ast.ListComp) and len(n.generators)==1:
            g=n.generators[0];local=env.copy();out=[]
            for i in v(g.iter):
                self.bind(g.target,i,local)
                if all(self.val(cond,local) for cond in g.ifs):out.append(self.val(n.elt,local))
                self.check(out)
            return out
        if isinstance(n,ast.Call):
            self.lines.add(n.lineno)
            args=[v(a) for a in n.args]
            kw={a.arg:v(a.value) for a in n.keywords}
            self.tick(n)
            name=self.path(n.func,env)
            if name in self.functions:return self.invoke(self.functions[name],args,kw)
            if name=='range':return self.check(range(*args,**kw))
            if name in ('numpy.array','numpy.asarray') and len(args)==1 and not kw:
                a=plain(args[0])
                result=np.asarray(a)
                if result.dtype.kind not in 'iuf' or result.ndim>2:raise Indeterminate('只支持一维或二维数值数组')
                self.consume(result.size)
                return result
            if name=='numpy.linspace' and 2<=len(args)<=3 and set(kw)<={'num','endpoint'}:
                count=args[2] if len(args)>2 else kw.get('num',50)
                if type(count) is int and 0<=count<=4096 and all(type(x) in (int,float) for x in args[:2]):
                    self.consume(count)
                    return np.linspace(*args,**kw)
            if name=='numpy.arange' and not kw and 1<=len(args)<=3 and all(type(x) in (int,float) for x in args):
                start,stop,step=([0,*args,1] if len(args)==1 else [*args,1][:3])
                if abs((stop-start)/step)<=4096:
                    self.consume(math.ceil(abs((stop-start)/step)))
                    return np.arange(*args)
            if not kw:
                if name in ('enumerate','reversed','zip'):
                    return {'enumerate':enumerate,'reversed':reversed,'zip':zip}[name](*args)
                if name=='len':return len(*args)
                if name in SIMPLE and all(type(a) in (int,float,bool) for a in args):
                    return self.check(SIMPLE[name](*args))
                if name.startswith(('math.','numpy.')) and name.split('.')[-1] in MATH and (not name.startswith('numpy.') or hasattr(np,name.split('.')[-1])) and all(type(a) in (int,float) for a in args):
                    return self.check(MATH[name.split('.')[-1]](*args))
                if isinstance(n.func,ast.Attribute):
                    obj=v(n.func.value);method=n.func.attr
                    if isinstance(obj,np.ndarray) and method=='tolist' and not args:
                        self.consume(obj.size)
                        return obj.tolist()
                    if type(obj) is dict and method=='get':return obj.get(*args)
                    if type(obj) is list:
                        if method=='reverse':return obj.reverse(*args)
                        if method=='append' and len(args)==1 and len(obj)<4096:return obj.append(*args)
                        if method=='extend' and len(args)==1 and type(args[0]) in (list,tuple,range) and len(obj)+len(args[0])<=4096:
                            self.consume(len(args[0]))
                            return obj.extend(*args)
            raise Indeterminate('无法静态求值 '+ast.unparse(n.func)[:80]+'()')
        raise Indeterminate('不支持表达式 '+type(n).__name__)

def plain(value):
    # Bound expansion of shared or cyclic nested sequences before conversion.
    count=0
    def convert(x,depth):
        nonlocal count
        count+=1
        if count>20000 or depth>8:raise Indeterminate('返回值过大或层级过深')
        if isinstance(x,(list,tuple,np.ndarray)):return [convert(i,depth+1) for i in x]
        if type(x) is dict:return {k:convert(v,depth+1) for k,v in x.items() if type(k) is str}
        if isinstance(x,np.generic):return x.item()
        if type(x) in (int,float,bool,str,type(None)):return x
        raise Indeterminate('返回值含有动态对象')
    return convert(value,0)
