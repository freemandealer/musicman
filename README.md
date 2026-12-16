# Musicman

一个从听感出发的音乐制作技能。把「拍子好像是对的，但我不知道在哪里进」变成一次能验证的修改，从上一句末尾开始听，分别核对谱面、实际起音和换气，先去掉可能让人误判重拍的声音，再用没有主唱的伴奏试进。

适用于原创录音、音频分轨、MIDI、器乐和有人声的作品。输入可以只有一小段声音。作品需要自由速度、摇摆、突然静止时，保留这些选择。

## 安装到 Codex

把仓库中的 [skills/musicman](skills/musicman/SKILL.md) 安装为一个技能。以下命令在新目录运行，已有同名技能时停下，先检查本地修改。

```sh
git clone https://github.com/freemandealer/musicman.git
cd musicman
dest="$HOME/.codex/skills/musicman"
mkdir -p "$HOME/.codex/skills"
test ! -e "$dest" && cp -R skills/musicman "$dest"
```

在新会话中使用 `$musicman`。文档可直接阅读。要运行音频脚本和仓库测试，在本机准备 Python 3.10+、Git、FFmpeg 与 ffprobe，使用同一虚拟环境。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r skills/musicman/scripts/requirements.txt
python -B -m unittest discover -s tests -v
```

测试在临时目录合成声音，无需歌曲、模型、网络和 GitHub 登录。拍点计算只依赖 Python 标准库。音频探测和试听另需 FFmpeg。人声工具使用 NumPy、SoundFile 和 Praat，分轨求和使用 NumPy 和 SoundFile。按需另备宿主、乐器、分离模型或其他渲染工具。

## 怎样用

> $musicman 先听录音，找出哪里有意放慢，哪里是偶然的漂移。保留第一个停顿，把后面的节奏和主唱一起理顺。给一段同起点的改前和改后试听。

> $musicman 这一段虽然更响，情绪却接不上。请从前两小节开始排查，比较低音延续和短句回应，保留后面突然停下的设计。两次出现都检查。

| 用途 | 从这里开始 |
| --- | --- |
| 录音修复、时间锚点、转调、MIDI、采样、混音与交付 | [制作与工具](skills/musicman/references/production.md) |
| 进唱、和声冲突、重音、情绪和收尾 | [听感诊断](skills/musicman/references/listening.md) |
| 节拍与实际起音对照 | [pulse.py](skills/musicman/scripts/pulse.py) |
| 响度、真峰值及 A/B 试听 | [audio.py](skills/musicman/scripts/audio.py) |
| 单旋律音域与时值、音高调整 | [voice.py](skills/musicman/scripts/voice.py) |
| 分轨与母带处理前总线的求和检查 | [stems.py](skills/musicman/scripts/stems.py) |
| 逐遍核对指定改动是否进入无损交付文件 | [revision.py](skills/musicman/scripts/revision.py) |

## 如何持续改进

每次制作结束时，技能都会检查新发现能否在其他作品复现。有新证据时，用合成材料验证改进，检查反例和已有 PR，再准备公开差异。单曲偏好和工程资料留在本地。

投稿默认关闭。已明确授权且有上游建分支权限的维护者可在 GitHub CLI 登录后执行一次下列命令。之后使用技能时，代理会在验证和隐私检查通过后主动向 `freemandealer/musicman` 开 PR。没有后台任务，也不会自动合并。

```sh
python skills/musicman/scripts/evolve.py enable
python skills/musicman/scripts/evolve.py status
```

随时执行 `python skills/musicman/scripts/evolve.py disable` 关闭本机投稿授权。完整流程见 [贡献指南](skills/musicman/references/evolution.md) 和 [evolve.py](skills/musicman/scripts/evolve.py)。
