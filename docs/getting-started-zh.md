<h1><picture><source media="(prefers-color-scheme: dark)" srcset="pictures/logo-dark.svg"><img src="pictures/logo-light.svg" alt="" width="32"></picture> Tidier</h1>

你所有的 Claude Code 对话，都在手机上一个 App 里，整整齐齐。[English](../README.md)

<p align="center">
<img src="pictures/what-idea-zh.webp" alt="先说一句，回头再做。想法在 Inbox 里等着，点一下 Start，agent 就破壳出来了。" width="405">
<img src="pictures/what-rounds-zh.webp" alt="不太对？再来一轮。agent 带着你的便签，从第一轮爬到第三轮，最上面就是你想要的那张图。" width="405">
<img src="pictures/what-assets-zh.webp" alt="做出来的东西，都在这儿。Assets 页里有项目的图片、视频和网页。" width="405">
<img src="pictures/what-projects-zh.webp" alt="每个项目，一栋小房子。五栋房子，这周花的时间越多就越高。" width="405">
<img src="pictures/what-terminal-zh.webp" alt="对话还是终端？点一下。同一段对话，左边是聊天，右边是终端。" width="405">
<img src="pictures/what-screens-zh.webp" alt="你的屏幕，你的颜色。电脑、平板和手机上的 Tidier，各用各的主题。" width="405">
</p>

## 装上

需要一台 Mac 或 Linux，上面有 git、Node.js 22.12 以上、Python 3.11 以上、tmux、OpenSSL 和 Claude Code。先运行一次 `claude`，登录好。Pro 或 Max 套餐就够用。

```bash
git clone https://github.com/jianpengyao/tidier.git ~/tidier
cd ~/tidier && ./setup.sh
```

问到密码就设一个，别的按回车就行。装好后打开 https://localhost:8439 ，浏览器警告证书是正常的。然后[在手机上打开](phone.md)。出门也想用，[先装 Tailscale](phone.md#1-pick-an-address)。

先知道这几件事：

- 它跑在你自己的电脑上，电脑要一直开着。
- agent 不会每一步都来问你，只在删某些东西之前问。[想改](safety.md)
- 安装时会改动文件夹以外的几处。[哪几处](uninstall.md#what-changed-outside-the-folder)
- 每次启动和每天一次，会发一个匿名的小信号。[不想发](phone.md#the-ping)
- 以前叫 Xylocopa。还在用的话，[这样搬过来](move.md)。
- 它不是 Anthropic 做的。

App 里的按钮都是英文，下面照原样写。

## 让 agent 干活

点中间的加号，想让它做什么就写什么，像跟朋友说话一样。点 **Pick a project**，选 `random-things`（装好就有），再点 **Start**。聊天在 **Chats** 里，不用一直盯着。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-new-idea-dark.webp"><img src="pictures/guide-new-idea-light.webp" alt="点加号后弹出的面板。上面写着：做一个带时钟的网页。项目选的是 random-things，Start 上画了个圈。" width="392" align="top"></picture>
</p>

想加自己的项目，长按加号，起个名字，贴上 GitHub 地址。已经放在 `~/tidier-projects` 里的文件夹，到 Projects 页点一下圆箭头就会出现。

App 会把自己给 agent 定的规矩写进项目的 `CLAUDE.md`，你写的排在后面。你的太长的话，会挪到 `README.md`。

## 先记下来

没空就点 **Save**，想法会放进 **Inbox**。等有空了，在那里点开它，选个项目，点 **Start**。

攒太多了就点上面的 **Tidy up**。会有个 agent 帮你整理，开工之前先问你。

## 谁在等你

圆按钮上的数字是还没看的消息。点一下，直接进等得最久的那个聊天。回完再点，就到下一个。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-unread-button-dark.webp"><img src="pictures/guide-unread-button-light.webp" alt="聊天列表，角上的圆按钮显示 5。" width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-question-dark.webp"><img src="pictures/guide-question-light.webp" alt="agent 问剩下的半个鸡蛋怎么办，给了三个选项。" width="323" align="top"></picture>
</p>

现在不想管？点聊天上方的沙漏，明天或者下周之前它都不会吵你。

## 再来一轮

不是你要的？点 **Stop**，选 **Redo**，写上哪里要改，再点一次 **Stop**。任务会带着你的话回到 Inbox。这次试过什么，也会写成一小段总结交给下一个 agent。

## 找 agent 做的东西

打开一个项目，把上面那排标签往左滑，最后一个就是 **Assets**。聊天里提到过的图片、视频、网页和文档都在这儿，网页点一下就能打开。

想留住某条消息，双击它，点书签。以后在项目页里找得到。

## 看看终端

点聊天上方的终端图标，看到的就是 Claude Code 里的同一段对话，两边都能打字。

你自己在项目文件夹里开的 Claude Code，会出现在 Chats 最上面。点 **Add** 就收进来了。如果按钮是 **Move here**，点它，终端里的会关掉，转到 App 里接着聊。

## 动动嘴就行

这个要 OpenAI 的 key，录音也会发给 OpenAI。把 key 写进 `~/tidier/.env` 的 `OPENAI_API_KEY`，在 `~/tidier` 里运行 `./tidier restart`。之后点麦克风，说话，说完再点一下。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-voice-dark.webp"><img src="pictures/guide-voice-light.webp" alt="说话的时候麦克风是红的，旁边是剩下的时间。" width="392" align="top"></picture>
</p>

## 换个颜色

点 Chats 上方那个小小的 **OK**，往下翻一点就是主题，字的大小也在那里。

## 这周时间去哪儿了

Projects 页上的时钟会告诉你，每个项目的聊天你一共开了多久。项目上方的小圆环是这周任务的成功率，重做的会拉低它。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-time-dark.webp"><img src="pictures/guide-trackers-time-light.webp" alt="这周十二个小时，按天和按项目分开。" width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-trackers-success-dark.webp"><img src="pictures/guide-trackers-success-light.webp" alt="这周 20 个任务，完成 18 个，失败 2 个，圆环上写着 90。" width="392" align="top"></picture>
</p>

懒得看，想直接问，可以[接上 Claude Duet](remote-mcp.md)。

## 顺手的小技巧

- 长按圆按钮，最多可以并排看四个聊天。
- 长按一张卡片，可以一次选好几个。
- 双击一条消息，可以复制，也可以从那里另开一个聊天。
- 聊天里，纸飞机旁边的时钟：晚点再发。
- Chats 页的搜索连以前聊天里的话也找得到。
- **Worktree**：agent 在自己的一份代码里改，前提是项目用了 git。
- **Auto**：agent 不用每一步都问你。
- Claude Code 里给 Bedrock、Vertex 或 LiteLLM 做的设置，在这里一样有效。

其他几页是英文的：[手机设置](phone.md)、[agent 能做什么](safety.md)、[出问题了](troubleshooting.md)、[Dropbox](dropbox-sync.md)、[卸载](uninstall.md)。
