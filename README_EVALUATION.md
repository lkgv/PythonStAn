# PythonStAn 论文评测版

此目录是论文实际测试的源码快照。源码提交与树对象见 SOURCE_PROVENANCE.json。
发行包保留分析器、仓库原生评测脚本和测试夹具，移除了 Git 元数据及 CI 配置。
Linux x86-64 可使用以下命令重建环境，无需安装被测项目依赖。

    conda create -n pythonstan-paper --file PythonStAn/environment-explicit-linux-64.txt
    conda activate pythonstan-paper
    python -m pip install -r PythonStAn/requirements-evaluation.txt

从数据包运行 evaluate_static.py 时，通过 --analyzer 指向此目录。
位于同一父目录时使用 --analyzer ./PythonStAn。
