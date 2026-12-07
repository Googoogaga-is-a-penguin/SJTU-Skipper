# 课堂记录

[00:00 - 01:10] 语音转写：
先通知一下，本周五的习题课教室从下院 105 改到中院 204，时间还是下午两点。另外期中试卷大家考得不错，改卷的时候发现有同学把正交矩阵写成对角矩阵，周末我在玉兰苑喝咖啡的时候还在跟助教感叹符号习惯的重要性。

[01:11 - 03:30] 语音转写：
今天证明实对称矩阵谱定理：任意 $n$ 阶实对称矩阵 $A \in \mathbb{R}^{n \times n}$（满足 $A^T = A$），第一步先证它的复特征值其实全都是实数：设 $A v = \lambda v$（$v \neq 0 \in \mathbb{C}^n$），考察埃尔米特内积 $\bar{v}^T A v$，利用 $A$ 是实对称矩阵得到 $\bar{\lambda} \|v\|^2 = \lambda \|v\|^2$，所以 $\lambda \in \mathbb{R}$。第二步最关键：取实单位特征向量 $u_1$，令 $W = \operatorname{span}\{u_1\}^\perp$，为什么 $W$ 是 $A$-不变子空间？在矩阵不是对称的时候这根本不成立！因为 $A^T = A$，对任意 $w \in W$，$u_1^T (A w) = (A^T u_1)^T w = (A u_1)^T w = \lambda_1 u_1^T w = 0$，这就证出了 $A w \in W$，然后对维数 $n$ 作数学归纳法即得存在正交矩阵 $Q$ 使 $Q^T A Q = \Lambda$。

[02:00 - 02:20] 板书增量：
实对称谱定理：$A \in \mathbb{R}^{n \times n}, A^T = A \iff \exists Q \in O(n): Q^T A Q = \operatorname{diag}(\lambda_1, \dots, \lambda_n)$
关键引理：$w \perp u_1 \implies \langle u_1, A w \rangle = \langle A^T u_1, w \rangle = \lambda_1 \langle u_1, w \rangle = 0$

[03:31 - 05:00] 语音转写：
看个二阶例子 $A = \begin{pmatrix} 2 & 1 \\ 1 & 2 \end{pmatrix}$。特征多项式 $(\lambda-2)^2 - 1 = 0$ 解出 $\lambda_1 = 3, \lambda_2 = 1$（这步大家很熟直接写结论），对应单位正交特征向量 $q_1 = \frac{1}{\sqrt{2}}(1, 1)^T$，$q_2 = \frac{1}{\sqrt{2}}(1, -1)^T$，拼成正交矩阵 $Q$ 即可正交对角化。注意如果是一般非对称实矩阵比如 $\begin{pmatrix} 1 & 1 \\ 0 & 1 \end{pmatrix}$，就不能正交对角化。
