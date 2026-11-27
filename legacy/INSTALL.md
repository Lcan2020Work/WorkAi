# 安装与环境配置操作手册 (Windows PowerShell)

本文档记录在 Windows 环境下配置 Python 3.14 与 Streamlit 的完整流程，
重点说明环境变量生效机制及常见排错方案，可作为团队内部避坑指南或重装环境备忘录。

## 1. 基础环境安装

### 1.1 安装 Python 3.14
1. 下载并运行 Python 3.14 官方安装包（文件名形如 python-3.x.x-amd64.exe，
   注意是 .exe 安装包，不是 .tgz / Source 源码包，源码包在 Windows 无法双击安装）。
2. 关键步骤：安装向导第一屏务必勾选 "Add Python to PATH"。
3. 选择 "Install Now" 完成安装。默认安装路径通常为：
   C:\Users\<你的用户名>\AppData\Local\Python\pythoncore-3.14-64\

### 1.2 安装 Streamlit
打开 PowerShell 执行：

    pip install streamlit openai

安装完成后，streamlit.exe 会被放置在 Python 安装目录下的 Scripts 文件夹中。

---

## 2. 核心避坑：环境变量与 PowerShell 会话机制

### 问题现象
在系统设置中确认已添加 Scripts 目录到 PATH，但运行 streamlit --version 仍报错：
    无法将“streamlit”项识别为 cmdlet、函数、脚本文件或可运行程序的名称...

### 根本原因
Windows 环境变量修改仅对新启动的进程生效。已经打开的 PowerShell 窗口持有的是
修改前的旧环境变量快照，即使系统设置里加了路径，当前窗口也无法感知。

### 解决方案（二选一）

方案 A：强制刷新当前会话 PATH（推荐，无需关窗口）

    $env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")

执行后验证：

    streamlit --version
    # 预期输出：Streamlit, version 1.58.0

方案 B：彻底重启终端
关闭所有 PowerShell 和 VS Code 窗口，重新打开一个全新终端窗口即可自动加载最新 PATH。

---

## 3. 环境验证与诊断命令

    # 1. 检查当前会话 PATH 是否包含目标目录
    $env:Path -split ';' | Select-String 'pythoncore-3.14'

    # 2. 确认 streamlit.exe 是否真实存在于磁盘
    Test-Path "C:\Users\<你的用户名>\AppData\Local\Python\pythoncore-3.14-64\Scripts\streamlit.exe"

    # 3. 绕过 PATH 直接启动（终极备用方案，与 streamlit run app.py 完全等价）
    python -m streamlit run app.py

如上述仍异常，可用以下命令核对注册表中的 PATH 是否真正写入：

    [System.Environment]::GetEnvironmentVariable("Path","User") -split ';' | Select-String 'pythoncore-3.14'
    [System.Environment]::GetEnvironmentVariable("Path","Machine") -split ';' | Select-String 'pythoncore-3.14'

---

## 4. 启动应用

    cd E:\WorkAi
    streamlit run app.py

按 Ctrl + C 停止服务。

## 5. 备注
- 保持当前终端窗口开启：Streamlit 运行依赖该终端，关闭即停止。
- Python 3.14 仍处活跃开发阶段，若后续某些第三方库报错，可切换回 Python 3.12。
