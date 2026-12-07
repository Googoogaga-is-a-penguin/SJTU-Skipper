# 完整笔记：知识

老师先讲了一致收敛的定义：对任意 $\varepsilon > 0$ 存在 $N$ 使 $|f_n(x)-f(x)| < \varepsilon$．

然后讲了魏尔斯特拉斯 M 判别法：$|u_n(x)| \le M_n$ 且 $\sum M_n$ 收敛则一致收敛．

接着讲了逐项积分：$\lim \int_a^b f_n(x) dx = \int_a^b f(x) dx$，还举了 $f_n(x) = \frac{1}{n} \mathbf{1}_{[0,n]}(x)$ 的反例．

最后算了例题 $\int_0^\pi x \sum_{n=1}^\infty \frac{\cos(nx)}{n^3} dx$，一步步详细展开两次分部积分求原函数，得到 $\sum_{n=1}^\infty \frac{(-1)^n - 1}{n^5}$．
