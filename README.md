# shuziren_demo

腾讯数智人 Python Demo：支持预设剧本播报、后台问题输入、百炼大模型生成回答，并在剧本小段结束后插播最新问题答案。

## 启动

先配置环境变量，或参考 `.env.example` 在系统环境里设置：

```powershell
$env:TENCENT_IVH_APPKEY="your_tencent_ivh_appkey"
$env:TENCENT_IVH_ACCESSTOKEN="your_tencent_ivh_accesstoken"
$env:TENCENT_IVH_PROJECT_ID="your_tencent_ivh_project_id"
$env:TENCENT_IVH_PROTOCOL="rtmp"
$env:BAILIAN_API_KEY="your_bailian_api_key"
```

然后运行：

```powershell
cd D:\shuziren\interact_avatar_demo
python .\tencent_virtual_human_completeV1.py
```

进入菜单后选择 `3`，即可启动“剧本播报 + 最新问题插播回答”模式。

## 依赖

```powershell
pip install requests websocket-client
```

音频驱动模式需要额外安装 `pydub` 及相关音频依赖；文本播报模式不需要。
