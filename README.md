# 小羊机器人 · Lamb Agent

小羊是一只正在开发的语音陪伴机器人。你可以为它选一种性格，也可以决定让它记住哪些事。我们希望，昨天你跟它聊过上台前的紧张，今天只说一句“我讲完啦”，它就能接上昨天的话题。

小羊没有屏幕，不会移动，也没有触摸感知。它主要靠听和说来回应你，第一版暂不使用摄像头。

> **开发中** · 当前可在终端进行多轮文字对话，也可在 Mac 上本地听写和朗读，由 OpenAI 处理文字。性格切换和跨会话记忆仍是设计目标。

## 在本机和小羊聊天

在项目目录打开终端，使用 Python 3.9 或更高版本。Python 部分只依赖标准库。

```sh
python3 main.py
```

默认使用 **本机 Qwen3‑1.7B**，无需 API Key，也没有云端推理费。程序会启动只监听 `127.0.0.1` 的 llama.cpp 服务，通过 `/v1/chat/completions` 对话，正常退出时关闭服务。即使环境中已有云端密钥，也不会自动切到云端。

- 可说“你好，以后我叫你咩咩，你就说 hi”，也可输入 `/name 咩咩 hi`。单独输入“咩咩”时只回 `hi`，输入“咩咩，讲个故事”时正常聊天。仅改名可用 `/name 小白`，保留已有回应。
- 昵称和回应保存在本机 `.local/identity.json`，重启和清空会话后仍生效，不提交到 Git。云端模式下，普通对话的系统提示会包含机器人昵称。
- 输入 `/clear` 清空当前上下文，输入 `/exit` 退出。每次最多带上最近 3 轮成功对话，单次输入最多 500 个字符，回复上限 160 Token。程序不把对话写入文件。
- 换到新机器时，Apple 芯片 Mac 先运行 `sh setup_local.sh`。首次安装需联网，从 [llama.cpp 官方发布页](https://github.com/ggml-org/llama.cpp/releases/tag/b13681) 和 [魔搭社区千问仓库](https://www.modelscope.cn/models/Qwen/Qwen3-1.7B-GGUF) 下载约 1.85 GB 文件到 `.local/`，校验 SHA-256。下载中断可重新运行安装脚本。
- 其他平台可自行安装兼容的 `llama-server` 到 PATH，并将同一模型放到 `.local/Qwen3-1.7B-Q8_0.gguf`。本地推理使用运行程序的电脑资源，尚未在机器人主板上测试。
- 只想测试输入输出时，运行 `python3 main.py --echo`。运行 `python3 -m unittest discover -s test -v` 可以离线测试代码。

## Mac 中文语音

支持 macOS 26，需要 Xcode 命令行工具、系统普通话（中国大陆）听写资源和 Tingting 音色。首次运行会用 Swift 编译本机采集组件到 `.local/lamb-listen`。原有文字模式不需要这些依赖。

| 在终端运行 | 效果 |
| --- | --- |
| `python3 main.py --voice-test --silent` | 本机用“月亮的故事”样本检查合成、停顿、静音和听写，无录音、无外放、无 API 调用 |
| `python3 main.py --voice-test --builtin` | 从内置扬声器播放提示，按回车说一句话，识别后复述，不调用模型 |
| `python3 main.py --voice --builtin` | 内置麦克风听写，文字交给 GPT-5.4 mini，内置扬声器朗读回复 |
| `python3 main.py --voice` | 同样使用 GPT，输入输出跟随当前系统默认设备，包括 AirPods |

开始语音对话时输入 `OPENAI` 确认。**按回车启动一轮，看到“正在听”再开口**。安静约 1.1 秒自动停止，连续无声约 8 秒放弃，单次采集最长约 20 秒。转写后，可按回车发送、直接输入修正文字或输入 `/skip` 跳过。每轮播放完毕后等待下一次回车。可用 `/clear` 清空聊天、`/exit` 退出。

麦克风录音仅在内存中处理，普通话听写和朗读使用本机系统组件。仅文字对话消耗 OpenAI 额度，发送范围同下方文字模式。无声自检不会调用模型或访问音频硬件，无法证明实体麦克风和扬声器正常。语音模式不会更改系统音量。使用 `--builtin` 时即使连接耳机也会尝试外放。

如果终端无法录音，请检查“系统设置 → 隐私与安全性 → 麦克风”中运行程序的 VS Code 或终端权限，以及“声音 → 输入”的设备电平。无声自检通过但听不到朗读时，请核对系统输出设备、静音和音量。

## OpenAI API 个人开发测试

仅在 [OpenAI 支持的国家和地区](https://help.openai.com/zh-hans-cn/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories) 使用。请勿向未支持地区提供该服务。中国内地用户可使用本地千问或百炼北京区。

在项目根目录运行 `python3 main.py --openai`，按提示输入 `OPENAI` 后发送普通问题。单独叫昵称、改名和 `/clear` 均在本机处理。默认的 `python3 main.py` 仍运行本地模型。各模式之间不会自动切换。

- Mac 端优先读取钥匙串服务 `com.lambagent.openai`、账户 `LambChat-Dev`。缺少该条目时可使用环境变量 `OPENAI_API_KEY`。不要把密钥写进项目、截图或对话。密钥过期时需在平台新建并在钥匙串中更新相应条目。
- 使用 [GPT-5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini) 的 Chat Completions 接口，普通对话发送机器人昵称、当前输入和最近三轮历史。每次最多生成 256 Token，请求设置 `store=false`。调用消耗 API 额度，按账号实际计费规则结算，额度和密钥分别到期。
- 仅需 Chat Completions 的 Request 权限。请在 [API Keys](https://platform.openai.com/api-keys) 管理密钥有效期与费用上限，在 [Billing](https://platform.openai.com/settings/organization/billing/overview) 核对余额。

## 可选的百炼北京区 API

使用云端时，当前输入和最近几轮对话会发给阿里云。**只想零调用费时，直接使用上面的本地模式。** 云端需要自己核实额度，程序无法读取账号的免费额度和停用开关状态。

1. 在[百炼控制台](https://bailian.console.aliyun.com/)选择华北 2（北京），查看 [Workspace ID](https://help.aliyun.com/zh/model-studio/obtain-the-app-id-and-workspace-id) 并创建同一空间的 [API Key](https://help.aliyun.com/zh/model-studio/get-api-key/)。
2. 在免费额度页查询 `qwen3.8-flash` 的剩余额度和到期时间。若只想试用，先开启[免费额度用完即停](https://help.aliyun.com/zh/model-studio/new-free-quota)，等配置生效再调用。如果没有额度或无法开启，请继续用本地模式。免费额度到期或耗尽后，默认按量计费。
3. 在 VS Code 的交互式终端运行 `python3 main.py --cloud`，输入北京区 Workspace ID 和 API Key。密钥输入时不显示，不写入文件。也可以预先设置环境变量 `DASHSCOPE_WORKSPACE_ID` 和 `DASHSCOPE_API_KEY`。
4. 输入 `QWEN` 确认。第一条需要模型回复的消息才发出请求。可测试“我今天上班好累啊”，再说“我明天要演讲，有点紧张”。单独喊昵称会在设备端处理，无法用于验证云端连接。

个人测试由电脑直接通过[北京区专属域名](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)调用千问，无需租服务器。密钥不要分发给用户或写入固件。程序关闭深度思考，不自动重试或切换模型。

按[百炼价格表](https://help.aliyun.com/zh/model-studio/model-pricing)估算，北京区 `qwen3.8-flash` 每百万输入和输出 Token 分别为 0.8 元和 2.7 元。假设每轮含历史共输入 500 Token、输出 80 Token，1000 轮文字对话约 0.62 元。实际费用取决于上下文长度、模型用量和当期价格，不包含未来的语音服务。

## 可选的自有服务器（单设备开发版）

用户设备运行 `python3 main.py --server`，通过 HTTPS 调用自有服务器的 `POST /v1/chat`。服务端在启动时选定模型，设备只能发送机器人昵称、当前文字及最多三轮历史。昵称设置与固定应答仍在设备上处理。服务器不持久保存对话，模型提供商的数据处理规则另计。

中国内地未列入 [ChatGPT 和 OpenAI API 支持地区](https://help.openai.com/zh-hans-cn/articles/7947663-chatgpt-and-openai-api-supported-countries-and-territories)，境外服务器不能改变服务对象所处地区。官方 API 模式使用独立的 OpenAI Platform 项目密钥。Azure OpenAI 属于独立云服务，只有在微软确认订阅和实际使用场景符合条件、且已经部署可用的聊天模型时才选用。参考[微软关于中国内地订阅资格的答复](https://learn.microsoft.com/en-us/questions/6012896/support-case-2609130010000058-stalled-10-days-main)与 [Azure OpenAI Chat API](https://learn.microsoft.com/en-us/rest/api/aifoundry/azureopenai/chat)。

### 服务器设置

在受控服务器上放置 `gateway.py`、`agent/openai_chat.py`、`agent/provider.py` 和 `agent/personality.py`，不需要本地模型或 `.local/` 目录。通过服务管理器注入环境变量，任选一行配置。

| LAMB_PROVIDER | 只在服务器设置的变量 |
| --- | --- |
| `openai` | `OPENAI_API_KEY`，仅在支持地区为支持地区用户提供服务 |
| `qwen` | `DASHSCOPE_WORKSPACE_ID`、`DASHSCOPE_API_KEY`，使用百炼北京区 |
| `azure` | `AZURE_OPENAI_RESOURCE`（仅资源名）、`AZURE_OPENAI_DEPLOYMENT`（聊天模型的部署名）、`AZURE_OPENAI_API_KEY` |

另外要设置 `LAMB_DEVICE_TOKEN`，可用 `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` 生成并通过安全渠道配置到设备。它独立于模型密钥。请勿将任何令牌提交到 Git。

在 Linux 服务器的虚拟环境中从项目根目录启动单进程 WSGI 服务。

```sh
python3 -m pip install gunicorn
gunicorn --workers 1 --bind 127.0.0.1:8080 --timeout 60 'gateway:create_app()'
```

公网入口必须使用可信 HTTPS 证书，将 `/v1/chat` 转发至本机 8080，保留 Authorization 请求头，限制请求体为 32 KiB，不记录请求头和正文。不要直接公开 8080 端口。设备端只配置 `LAMB_SERVER_URL`（例如 `https://lamb.example.com`）和 `LAMB_DEVICE_TOKEN`，运行 `python3 main.py --server`，输入 `SERVER` 确认。只有本机联调允许 `http://127.0.0.1:8080`。

服务每秒最多接受一次推理，默认每进程滚动 24 小时最多 100 次，可用 `LAMB_CALL_LIMIT` 修改。重启清零，多进程不共享计数，失败也计入。该限制不能保证零扣费，仍需配置供应商额度保护。多设备正式部署前需引入逐设备凭据、撤销机制和共享的持久用量限制。

## 同一件事，三种小羊

假设你同意小羊记住昨天聊过的这件事。

> **昨天的你**　明天我要上台做分享，最怕刚开口就忘词。
>
> **今天的你**　我讲完啦，一句都没忘！

| 性格 | 小羊可能会怎么接话 |
| --- | --- |
| 开朗 | 咩！连最担心的开场都顺利过关啦！哪一段讲得最过瘾？ |
| 害羞 | 那个……我有点好奇，你上台说的第一句是什么呀？ |
| 毒舌 | 看来昨晚那场“开口就忘词”的灾难片，今天取消上映了。 |

性格决定小羊怎么说话，记忆帮助它听懂你在说哪件事。除了选择预设性格，也计划支持更细的自定义，比如“平时可以吐槽，听到我说累了就先别开玩笑”。

## 一轮对话怎么运转

对话核心借鉴 Pi Agent 的循环思路。先让小羊用文字完成一轮对话，再把语音识别和语音合成接到两端。这样即使玩偶和主板不在手边，也能单独测试小羊怎么接话。

1. **对话循环（Agent Loop）** 接收一句话，协调各模块生成回复，再等待下一句。
2. **上下文管理（Context Manager）** 整理最近几轮对话，按需补充与当前话题有关的用户记忆。
3. **人格系统（Personality）** 根据所选性格和自定义偏好，确定这次回复的语气。
4. **模型接口（Model Provider）** 把整理好的信息交给语言模型，将生成的文字交回对话循环。

小羊在同一次聊天里能接上上一句，靠的是**短期上下文**。像开头的例子那样，隔天开启新对话还能接着聊，则需要**长期记忆**。长期记忆计划只保留用户同意记住的内容，并支持查看、更正和删除。

## 开发路线

| 阶段 | 要做的事 | 怎样算跑通 |
| --- | --- | --- |
| 01 | 搭建文字对话循环 | 输入一句话，收到一条测试回复，还能继续输入 |
| 02 | 接入语言模型和短期上下文 | 连续聊两轮，小羊能听懂第二句里的“它”指什么 |
| 03 | 加入性格预设和自定义偏好 | 切换性格后，说话方式有区别，谈论的事实保持一致 |
| 04 | 接入语音识别和语音合成 | 说完一句话，能听到小羊的回答，随后可以接着说 |
| 05 | 加入长期记忆 | 新对话能用到已确认的记忆，删除后再开新对话就不再引用 |

### 第一个多轮对话测试

可用下面两句话检查上下文是否生效。

> **你**　我给新买的绿萝取了个名字，叫豆包。我想把它放在窗台上。
>
> **小羊**　那你每天拉开窗帘就能跟它打招呼了。
>
> **你**　考考你，我打算放到窗台上的是什么植物？我给它取了什么名字？

小羊应该能答出“绿萝”和“豆包”。再开一个空白会话，不传入历史消息或长期记忆，只问最后一句。这时小羊应该请你补充信息，避免凭空猜一个名字。
