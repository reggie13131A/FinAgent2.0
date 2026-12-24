"""V3 research kernels from states.py and regime_run.py."""
import numpy as np
import pandas as pd

def matrix(haz,leave):
    k,m=haz.shape
    a=np.zeros((k*m,k*m))
    for j in range(k):
        for u in range(m):
            a[j*m+u,::m]=leave[j]*haz[j,u]
            a[j*m+u,j*m+min(u+1,m-1)]+=1-haz[j,u]
    assert np.allclose(a.sum(1),1)
    return a

def filter_rows(x,mu,var,a,m):
    e=np.exp(-.5*(((x[:,None,:]-mu)**2/var)+np.log(var)).sum(2)).repeat(m,axis=1)
    f=np.empty_like(e)
    state=np.zeros(3*m)
    state[::m]=1/3
    norm=np.empty(len(x))
    for t,row in enumerate(e):
        state=state*row
        norm[t]=state.sum()
        f[t]=state/norm[t]
        state=f[t]@a
    return f,e/norm[:,None],np.log(norm).sum()

def fit(x,n,m):
    z=x[:n]
    mu=np.array([[-.65,.35],[0.,-.6],[.65,.35]])
    var=np.ones_like(mu)
    leave=(1-np.eye(3))/2
    haz=np.full((3,m),.1)
    for it in range(30):
        a=matrix(haz,leave)
        f,b,ll=filter_rows(z,mu,var,a,m)
        back=np.ones_like(b)
        for i in range(n-2,-1,-1):
            back[i]=a@(b[i+1]*back[i+1])
        gamma=(f*back).reshape(n,3,m).sum(2)
        assert np.allclose(gamma.sum(1),1)
        count=gamma.sum(0)
        if count.min()<1: raise ValueError("degenerate state")
        mu=gamma.T@z/count[:,None]
        var=np.maximum(gamma.T@(z*z)/count[:,None]-mu**2,.025)
        trans=(f[:-1].T@(b[1:]*back[1:]))*a
        exits=trans[:,::m].reshape(3,m,3).copy()
        for j in range(3):exits[j,:,j]=0
        leave=exits.sum(1)+(1-np.eye(3))
        leave/=leave.sum(1)[:,None]
        total=trans.sum(1).reshape(3,m)
        for group in ([slice(None)] if m==1 else [slice(0,1),slice(1,5),slice(5,6)]):
            haz[:,group]=((exits[:,group].sum((1,2))+1)/(total[:,group].sum(1)+10))[:,None]
    a=matrix(haz,leave)
    f,_,_=filter_rows(x,mu,var,a,m)
    order=np.argsort(mu[:,0])
    return f[n:].reshape(-1,3,m)[:,order,:],mu[order],haz[order],count[order]/n

def observed(x):
    r=np.log(x.close).diff()
    d=pd.DataFrame({'close':x.close})
    for h in [5,20]:
        d[f'v{h}']=np.sqrt(252*r.pow(2).rolling(h).mean())
        d[f'cut{h}']=d[f'v{h}'].shift().rolling(756,min_periods=700).quantile(.8)
    d['low']=d.v20.shift().rolling(756,min_periods=700).quantile(.2)
    d['risk']=np.select([d.v20>=d.cut20,d.v20<=d.low],['高','低'],default='中')
    d['ret20']=x.close.pct_change(20)
    d['strength']=r.rolling(20).sum()/np.sqrt(r.pow(2).rolling(20).sum())
    assert d.loc['2008':,['strength','v20','low','cut20','cut5']].notna().all().all()
    d['raw']=np.select([d.strength>=1,d.strength<=-1],['上行','下行'],default='震荡')
    stay='震荡'; seq=[]
    for u,raw in zip(d.strength,d.raw):
        if raw!='震荡':stay=raw
        elif not ((stay=='上行' and u>.5) or (stay=='下行' and u<-.5)):stay='震荡'
        seq.append(stay)
    d['trend']=seq
    for k in ['risk','trend']:
        d[k+'_days']=d.groupby(d[k].ne(d[k].shift()).cumsum()).cumcount()+1
    return d.loc['2008':].copy()

def one(obs,y,m):
    tr=obs[(obs.index.year>=y-5)&(obs.index.year<y)]
    te=obs[obs.index.year==y]
    z=((pd.concat([tr,te])-tr.mean())/tr.std(ddof=0)).clip(-6,6)
    f,mu,haz,share=fit(z.values,len(tr),m)
    order=mu[:,1].argsort()
    prefix='h' if m==1 else 's'
    a=pd.DataFrame(f.sum(2)[:,order],index=te.index,columns=[prefix+j for j in 'LMH'])
    if m==6:a['age6']=f[:,:,-1].sum(1)
    return a,[dict(year=y,model=prefix,order=i,old_rank=int(j),mean_range_z=mu[j,1],weight=share[j]) for i,j in enumerate(order)]

