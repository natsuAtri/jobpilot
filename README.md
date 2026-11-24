# JobPilot

通过对话找岗位、完善简历的本地 AI 求职助手。

导入简历后，可以直接告诉 Agent：「找上海适合我的实习岗位」「看看上次那批岗位」「针对第二个岗位定制简历」。

## 核心功能

- **对话求职**：搜索岗位、查看详情、分析适配度，回看历史搜索结果。
- **简历管理**：导入 PDF、解析复核、分章节编辑，维护个人资料库。
- **简历定制**：根据岗位生成修改建议，由用户终审确认。
- **预览与导出**：支持墨蓝、石墨两种主题，导出 PDF 后回读校验。
- **模型配置**：在页面填写服务地址、模型名称和 API Key，支持测试连接。

## 运行示例

以下为当前界面的功能演示，简历、岗位和分数均使用虚构数据，不代表实时招聘结果。

**对话找岗位**：通过自然语言搜索、追问，右侧保留岗位列表。

![对话找岗位与候选列表](docs/images/demo-chat.png)

**简历编辑**：按章节整理经历，编辑项目职责、时间和技术栈。

![结构化简历编辑](docs/images/demo-resume.png)

**模型设置**：填写模型服务与 API Key，测试连接后保存。

![模型连接设置](docs/images/demo-settings.png)

## 快速开始

准备 **Python 3.12** 和本机 **Chrome**。在项目目录创建虚拟环境：

```bash
python -m venv .venv
```

激活环境：Windows PowerShell 使用 `.venv\Scripts\Activate.ps1`；macOS / Linux 使用 `source .venv/bin/activate`。

```bash
python -m pip install -r requirements.txt
python run.py
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，依次完成：

1. 在「模型设置」填写支持 Chat Completions 和工具调用的模型服务，测试连接并保存。
2. 在「我的简历」导入一份**有文本层的 PDF**，复核解析结果。
3. 回到「AI 工作台」，通过对话让 Agent 找岗位或定制简历。

页面配置保存后无需重启。也可复制 [`.env.example`](.env.example) 为 `.env` 填写配置；页面配置优先。

如需启用语义检索与精排，可额外安装：

```bash
python -m pip install -r requirements-rag.txt
```

语义检索使用本地 BGE 模型和 Qdrant 持久化索引（`data/vectors/`），无需单独启动数据库服务。模型目录为 `models/bge-small-zh-v1.5/`；精排另需 `models/bge-reranker-v2-m3/`。缺少依赖、模型或索引不可用时，个人事实问答回退到当前原文和关键词检索。短简历直接读取全文，长简历使用混合检索；引用与事实审核在回答展示前完成。当前本地索引适用于单进程运行。

## 使用说明

- 面向本地单用户使用；扫描件 PDF 暂不支持。
- 岗位搜索目前接入前程无忧；登录、验证码及最终投递由用户完成。
- 运行数据保存在 `data/`，调用 AI 时会将必要内容发送至配置的模型服务。
- 密钥、简历、数据库和浏览器登录状态已由 `.gitignore` 排除，不随代码提交。

## 文档

[学习与面试指南](docs/learning-guide.md) · [技术报告](docs/technical-report.md) · [设计文档](docs/design.md) · [已知问题](docs/known-issues.md) · [更新日志](docs/changelog.md) · [路线图](docs/roadmap.md)

## 许可

[MIT](LICENSE)
