import numpy as np, subprocess
def ff(args, inp=None):
    return np.frombuffer(subprocess.run(['ffmpeg','-v','error']+args+['-f','f32le','-ac','1','-ar','16000','-'],input=inp,capture_output=True).stdout,dtype='<f4')
def xcorr(a,b):
    n=len(a)+len(b); N=1<<(n-1).bit_length()
    return np.fft.irfft(np.fft.rfft(a,N)*np.conj(np.fft.rfft(b,N)),N)[:len(a)-len(b)+1]
ref=ff(['-i','in48.wav']); ref2=np.concatenate([ref,ref])
for name,sr in [('off',44100),('off2',44100),('on',48000),('on2',48000)]:
    y=ff(['-f','f32le','-ar',str(sr),'-ac','1','-i',name+'.f32'])[16000*2:16000*32]
    c=xcorr(ref2[:16000*45], y[:16000*8]); lag=int(np.argmax(np.abs(c)))
    r=ref2[lag:lag+len(y)]; g=float(np.dot(y,r)/np.dot(r,r)); e=y-g*r
    snr=10*np.log10(np.sum((g*r)**2)/np.sum(e**2))
    W=8000; n=len(y)//W
    rat=np.array([10*np.log10((np.sum(y[i*W:(i+1)*W]**2)+1e-12)/(np.sum((g*r[i*W:(i+1)*W])**2)+1e-12)) for i in range(n)])
    Y=np.abs(np.fft.rfft(y))**2;R=np.abs(np.fft.rfft(g*r))**2; f=np.fft.rfftfreq(len(y),1/16000)
    br=[10*np.log10(Y[(f>=a)&(f<b)].sum()/R[(f>=a)&(f<b)].sum()) for a,b in [(0,100),(100,300),(300,1000),(1000,3000),(3000,8000)]]
    print(f"{name:5} 增益 {g:.3f} 线性残差SNR {snr:5.1f}dB | 0.5s窗 输出/输入 min {rat.min():5.1f} p5 {np.percentile(rat,5):5.1f} p50 {np.median(rat):4.1f} | 频带 <100/100-300/300-1k/1-3k/3-8k: "+" ".join(f"{v:+.1f}" for v in br))
print("--- 相位无关：STFT 幅度谱比较（32 ms 帧）")
def stft(x,n=512,h=256):
    w=np.hanning(n); m=(len(x)-n)//h
    return np.abs(np.array([np.fft.rfft(w*x[i*h:i*h+n]) for i in range(m)]))
for name,sr in [('off',44100),('on',48000),('on2',48000)]:
    y=ff(['-f','f32le','-ar',str(sr),'-ac','1','-i',name+'.f32'])[16000*2:16000*32]
    c=xcorr(ref2[:16000*45], y[:16000*8]); lag=int(np.argmax(np.abs(c)))
    r=ref2[lag:lag+len(y)]
    best=None
    for d in range(-3,4):
        rr=ref2[lag+d:lag+d+len(y)]; v=np.dot(y,rr)
        if best is None or v>best[0]: best=(v,d)
    Y=stft(y);R=stft(r)
    k=np.sqrt((Y**2).sum()/(R**2).sum()); R=R*k
    fe_y=10*np.log10((Y**2).sum(1)+1e-12); fe_r=10*np.log10((R**2).sum(1)+1e-12); act=fe_r>np.percentile(fe_r,30)
    d=fe_y-fe_r
    lsd=np.sqrt(np.mean((20*np.log10(Y[act]+1e-6)-20*np.log10(R[act]+1e-6))**2,axis=1))
    print(f"{name:5} 最佳整数偏移 {best[1]} | 帧能量差(有声帧) p1 {np.percentile(d[act],1):+5.1f} p5 {np.percentile(d[act],5):+5.1f} p50 {np.median(d[act]):+4.1f} p99 {np.percentile(d[act],99):+4.1f} | 对数谱距离 LSD 中位 {np.median(lsd):.2f} dB p95 {np.percentile(lsd,95):.2f}")
