# Audio Review v0.2.0-rc.1

这是 macOS 源码候选版。验收请下载并解压 [v0.2.0-rc.1 源码 ZIP](https://github.com/leilong611-ai/audio-review/archive/refs/tags/v0.2.0-rc.1.zip)，不要用随 main 更新的 ZIP。环境要求见[中文说明](../README.zh-CN.md)。

## 新增功能

- 全库检索、单段回听、变速、回退、双击校对、段间焦点恢复和空转写重试。
- 星标、已确认、低置信度提示、术语、说话人、带原音出处的要点与筛选后 Markdown 导出。
- 手动导入聊天结果，或自选付费接口生成要点。WorkBuddy 需要开放平台授权，应用积分抵扣待核实。OpenAI 说话人分析会上传整条音频。确认前核对接收方与范围。
- 录音库新增 terms.json、review.json 和 analysis.json。原音、机器稿和人工校对版本独立保存。

## 验收记录

Linux Chromium 和 Python 使用合成音频、虚构转写及模拟接口。自动检查覆盖 Swift 编译和浏览器回归。以下项目需在 Mac 上验证。

在解压目录中运行以下命令。每次新验收都创建空库，避免演示 WAV 命中旧记录。只用虚构样本，不填密钥，不调用联网功能。

```zsh
/bin/zsh ./Start.command --check &&
  demo=$(/usr/bin/mktemp -d "$HOME/audio-review-rc1.XXXXXXXX") &&
  echo "$demo" &&
  /bin/zsh ./Start.command --data-dir "$demo"
```

1. 另开终端进入同一目录，运行 `/bin/zsh ./samples/make-demo.command`。打开启动终端打印的地址，确认录音库为空，再导入生成的 WAV，点击「本机转写」。
2. 搜索一个词，点只听本段，核对停止位置。双击正文修订，标星并导出 Markdown。
3. 在启动终端按 Ctrl+C，在同一终端运行 `/bin/zsh ./Start.command --data-dir "$demo"`，打开新打印的地址。确认修订和星标保留、机器稿仍是原文。不要重新执行建库命令。用手动导入模式核实要点回听。
4. 可选联网功能待真实账号验证。仅在接受对应平台费用和数据处理方式时使用。
