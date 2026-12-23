# 第一个 agent

先交给 agent 一件小事试试，别的慢慢看。还没装的话，[先装上](../README.md#install)。App 里的按钮都是英文，下面照原样写。[English](getting-started.md)

## 让 agent 干活

点中间的加号，想让它做什么就写什么，像跟朋友说话一样。点 **Pick a project**，选 `random-things`。这个项目装好就有，不值得单独建项目的事都可以放这儿。然后点 **Start**。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-new-idea-dark.webp"><img src="pictures/guide-new-idea-light.webp" alt="点加号后弹出的面板。上面写着：做一个带时钟的网页。项目选的是 random-things，纸飞机上画了个圈。" width="392" align="top"></picture>
</p>

agent 这就开工了，聊天在 **Chats** 里。不用一直盯着。

想加自己的项目，长按加号，起个名字，贴上 GitHub 地址。已经放在 `~/tidier-projects` 里的文件夹，到 Projects 页点一下圆箭头就会出现。

不管怎么加，App 都会把自己给 agent 定的规矩写进项目的 `CLAUDE.md`。你原来写的还在，排在后面。太长的话，会挪到 `README.md`。

## 先记下来，以后再说

有想法但没空，就别点 **Start**，点旁边的 **Save**。等有空了，打开 **Inbox**，点那条想法，选个项目，再点那里的 **Start**。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-pick-project-dark.webp"><img src="pictures/guide-pick-project-light.webp" alt="Inbox 里的一条想法，下面展开了项目列表。" width="392" align="top"></picture>
</p>

攒太多了就点上面的 **Tidy up**。会有个 agent 帮你整理。它先问你，你点头了，能开工的就直接开工。

## 谁在等你

圆按钮上的数字是还没看的消息。点一下，直接进等得最久的那个聊天。回完再点，就到下一个。有时候 agent 会让你选，点一个答案就行。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-unread-button-dark.webp"><img src="pictures/guide-unread-button-light.webp" alt="聊天列表，角上的圆按钮显示 5。" width="392" align="top"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-question-dark.webp"><img src="pictures/guide-question-light.webp" alt="agent 问剩下的半个鸡蛋怎么办，给了三个选项。" width="323" align="top"></picture>
</p>

现在不想管？点聊天上方的沙漏，明天或者下周之前它都不会吵你。不过里面没看的消息还是算在按钮的数字里。

## 做砸了

常有的事。点 **Stop**，选 **Redo**，写上哪里要改，再点一次 **Stop**。任务会带着你的话回到 Inbox。这次试过什么，也会写成一小段总结交给下一个 agent。

## 找 agent 做的东西

打开一个项目，把上面那排标签往左滑，最后一个就是 **Assets**。项目文件夹里的图片、视频、网页和文档，只要在聊天里提到过，都在这儿。网页点一下就能打开。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-assets-dark.webp"><img src="pictures/guide-assets-light.webp" alt="一个项目的 Assets 页，有图片、一段视频和一个网页。" width="392" align="top"></picture>
</p>

想留住某条消息，双击它，点书签。以后在项目页里找得到。

## 看看终端

点聊天上方的终端图标，看到的就是 Claude Code 里的同一段对话。两边都能打字。点箭头回来。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-terminal-dark.webp"><img src="pictures/guide-terminal-light.webp" alt="手机上的终端。" width="392" align="top"></picture>
</p>

如果你自己在某个项目的文件夹里开了 Claude Code，它会出现在 Chats 最上面。点 **Add** 就收进来了。如果按钮是 **Move here**，就点它。终端里的会关掉，转到 App 里接着聊。

## 动动嘴就行

这个要 OpenAI 的 key，录音也会发给 OpenAI。把 key 写进 `~/tidier/.env` 的 `OPENAI_API_KEY`，在 `~/tidier` 里运行 `./tidier restart`。之后点麦克风，说话，说完再点一下。红色的数字是还能说多久。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-voice-dark.webp"><img src="pictures/guide-voice-light.webp" alt="说话的时候麦克风是红的，旁边是剩下的时间。" width="392" align="top"></picture>
</p>

## 换个颜色

点 Chats 上方那个小小的 **OK**，进去就是 Monitor & Settings，往下翻一点是主题。也可以自己配颜色，或者把字调大。

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="pictures/guide-theme-picker-dark.webp"><img src="pictures/guide-theme-picker-light.webp" alt="主题列表，有浅色也有深色。" width="392" align="top"></picture>
</p>

## 这周时间去哪儿了

Projects 页上的时钟会告诉你，每个项目的聊天你开着看了多久。项目上方的小圆环是这周任务的成功率，重试会拉低它。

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
