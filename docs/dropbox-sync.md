# A copy in your Dropbox

Open a project, go to its settings and turn on **Dropbox Sync**. The first time, you log in to Dropbox. Then pick the folders you want to have there. You'll find them in your Dropbox under `Apps`, with one folder per project.

It only goes one way, from your computer to Dropbox. After the first time it only sends what has changed. Your project folder stays as it is, and you don't need the Dropbox app on the computer.

## Check what goes up

- Files with passwords, such as `.env`, go up like any other. To leave something out, tap **Extra ignore rules** below the list of folders. Write one name per line, as in a `.gitignore`.
- If you make a new folder in the project later, it isn't included. Tap **Folders...**, check it, and tap **Sync now**.
- It leaves out `.git`, `node_modules`, Python environments, caches, `build`, `dist`, `wandb`, links, and files over 2 GB.
- Your chats and tasks aren't in it. [Here is where they are](uninstall.md#keep-a-copy).

## When it sends

Soon after an agent has changed something. If you changed something yourself, tap **Sync now**.

A changed file replaces the one in Dropbox. A deleted file stays there, and so does everything else when you delete the project or turn the switch off.

## If something is wrong

- A red line below the switch means that some files didn't go up. It tries them again the next time. To find out which ones, ask an agent: "What went wrong with Dropbox?"
- You don't get back from the Dropbox login? Start again and tap **Use a code instead**.
- With more than 300,000 files it sends nothing. Pick fewer folders.
- To log out, disconnect the app in the settings of your Dropbox account. Then delete `data/dropbox/token.json` in `~/tidier` and restart the app.

You can also use a Dropbox app of your own. How that works is at the top of `orchestrator/dropbox_sync/__init__.py`.
