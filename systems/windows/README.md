# Windows OpenSSH 连接恢复

Windows 重装后，SSH 服务器主机密钥可能改变。先通过可信渠道核对新主机密钥指纹，再清除本机 `known_hosts` 中该地址的旧记录并重新连接。不要关闭主机密钥检查。

Windows OpenSSH 配置如果包含 `Match Group administrators`，管理员账户可能使用 `%ProgramData%\ssh\administrators_authorized_keys`，而不是用户目录下的 `authorized_keys`。恢复公钥时保留文件中已有的公钥，并根据服务器配置检查文件权限；常用配置仅允许 Administrators 和 SYSTEM 完全控制。

在客户端配置主机别名、用户名和公钥对应的 `IdentityFile` 后，用 `ssh -o BatchMode=yes -o PreferredAuthentications=publickey <别名> whoami` 验证免密登录。

## Herdr 远程连接

SSH 公钥登录可用后，可通过 `hc machine add <SSH别名> --install` 添加机器并安装远端组件。若 Windows 的 SSH 会话已提升权限，且同一用户已有桌面会话，Herdr 可能拒绝通过该 SSH 会话启动 core：在 Windows 桌面打开 Herdr，或在普通桌面终端运行 `hc server start`，然后重新连接。通过 `hc machine ls` 和远程命令检查连接；重启及退出登录后的自动恢复需另行验证。
