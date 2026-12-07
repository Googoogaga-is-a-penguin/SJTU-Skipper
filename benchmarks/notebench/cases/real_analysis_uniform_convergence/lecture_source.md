# 来源缺口

[{"source": "visual", "start": 240.0, "end": 260.0, "error": "VLM output reached the model token limit", "code": "token_limit", "attempts": 1}]

# 课堂记录

[00:00 - 00:45] 语音转写：
同学们早上好，昨天东川路风特别大，我骑车去上院差点把眼镜吹飞了，大家深秋早八还是多穿件外套。顺便先说个重要通知：第五周周四晚上 23:59 前在 Canvas 提交习题集 4（第 3.2 节第 2、5、8 题），下周三随堂小测只考逐点收敛与一致收敛判别，不考幂级数。

[00:46 - 02:10] 语音转写：
好我们进入正题。上节课看到连续函数列 $f_n(x)=x^n$ 在闭区间 $[0,1]$ 上逐点收敛到不连续函数。原因是在 $x$ 靠近 $1$ 的地方收敛无限变慢。所以我们引入一致收敛：设函数列 $f_n$ 与 $f$ 定义在集合 $D$ 上，如果对任意 $\varepsilon > 0$，存在只依赖 $\varepsilon$ 的正整数 $N$，使得当 $n > N$ 时，对一切 $x \in D$ 都有 $|f_n(x) - f(x)| < \varepsilon$，就称 $f_n$ 在 $D$ 上一致收敛于 $f$，记作 $f_n \rightrightarrows f$。

[01:20 - 01:40] 板书增量：
定义（一致收敛）：$\forall \varepsilon > 0, \exists N(\varepsilon) \in \mathbb{N}^+, \forall n > N, \forall x \in D: |f_n(x) - f(x)| < \varepsilon$
等价刻画：$\lim_{n \to \infty} \sup_{x \in D} |f_n(x) - f(x)| = 0$

[02:11 - 03:55] 语音转写：
对于函数项级数 $\sum_{n=1}^{\infty} u_n(x)$，最常用的是卫尔斯特拉斯 M 判别法（ASR 误作：卫尔斯特拉斯 M 判别发）：如果在 $D$ 上能找到正数数列 $M_n$，满足对所有 $x \in D$ 有 $|u_n(x)| \le M_n$，并且常数项正项级数 $\sum M_n$ 收敛，那么函数项级数在 $D$ 上一致收敛。证明其实利用柯西准则几步就能写出来，黑板上我写一下关键不等式。

[04:00 - 04:20] 板书增量：
（注：04:00 - 04:20 板书识别缺口，见顶部来源缺口记录）

[04:21 - 06:15] 语音转写：
接下来看一致收敛与黎曼积分交换顺序定理：设 $f_n$ 在有限闭区间 $[a, b]$ 上黎曼可积，且在 $[a, b]$ 上一致收敛于 $f$，则极限函数 $f$ 在 $[a, b]$ 上也黎曼可积，并且 $\lim_{n \to \infty} \int_a^b f_n(x) dx = \int_a^b f(x) dx$。注意有限闭区间 $[a, b]$ 这个前提绝对不能丢！如果是无穷区间 $[0, +\infty)$，比如 $f_n(x) = \frac{1}{n} \chi_{[0, n]}(x)$，在 $[0, +\infty)$ 上一致收敛到 $0$，但每项积分恒等于 $1$，极限不等于积分！

[05:30 - 05:50] 板书增量：
定理（逐项积分）：$f_n \in R[a,b], f_n \rightrightarrows f \text{ on } [a,b] \implies \int_a^b f_n(x)dx \to \int_a^b f(x)dx$
反例（无穷区间失效）：$f_n(x) = \frac{1}{n} \mathbf{1}_{[0,n]}(x)$ on $[0, \infty)$, $\sup |f_n| = 1/n \to 0$, $\int_0^\infty f_n = 1 \neq 0$

[06:16 - 08:00] 语音转写：
最后算一个具体例题：求级数 $S(x) = \sum_{n=1}^{\infty} \frac{\cos(nx)}{n^3}$ 在 $[0, \pi]$ 上与 $x$ 相乘后的积分 $\int_0^{\pi} x S(x) dx$。先看一致收敛性，$|x \cos(nx) / n^3| \le \pi / n^3$，由于 $p$-级数 $\sum 1/n^3$ 收敛，满足 M 判别法，所以在有限闭区间 $[0, \pi]$ 上可以逐项积分！至于每一项 $\int_0^{\pi} x \cos(nx) dx$，用大家早已烂熟的分部积分做两次：原函数 $\frac{x \sin(nx)}{n}$ 代上下限得 $0$，减掉 $\int_0^{\pi} \frac{\sin(nx)}{n} dx = \frac{\cos(n\pi) - 1}{n^2} = \frac{(-1)^n - 1}{n^2}$。所以最终结果就是 $\sum_{n=1}^{\infty} \frac{(-1)^n - 1}{n^5}$。
