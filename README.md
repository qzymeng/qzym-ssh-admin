# QZYM SSH 管理中心

在项目根目录以 root 执行。仅在已确认来源的代码上运行部署或恢复脚本。

| 命令 | 用途 |
|---|---|
| `bash deploy.sh` | 首次初始化，已有发布时快进拉取 GitHub 并更新 |
| `bash deploy.sh init` | 显式初始化，已部署时拒绝执行 |
| `bash deploy.sh update` | 检查工作区并执行 git pull --ff-only 后发布 |
| `bash deploy.sh publish` | 直接发布本地代码，适合手工上传或改配置后使用 |
| `bash deploy.sh directory` | 配置 Logto 机器应用，重建后端容器以载入目录凭据 |
| `bash deploy.sh start` | 启动已有服务 |
| `bash deploy.sh status` | 检查 Compose 和 Agent |
| `bash backup.sh` | 生成完整备份及 SHA-256 文件 |
| `bash restore.sh --verify backups/文件名.tar.gz` | 只校验，不安装或启动 |
| `bash restore.sh` | 自动选择唯一包，有多个包时交互选择 |
| `bash restore.sh backups/文件名.tar.gz` | 指定可信备份恢复到空项目 |
| `bash deploy.sh --help` / `bash backup.sh --help` / `bash restore.sh --help` | 查看命令 |

## 首装前

目标为单台 Ubuntu 24.04，使用 systemd、OpenSSH、Bash、Python 3.11+、Git、Docker Engine 和支持 up --wait 的 Compose V2。项目针对 1Panel V2.6.1 的静态网站和容器管理方式设计。没有面板也能使用自建 HTTPS 反向代理和独立站点目录。容器构建使用 Node 24，无需宿主机 Node。需要访问 Docker、npm、系统软件源和 Logto。

1. 保留现有 SSH 连接和云控制台救援入口。首次部署前，结束由独立旧脚本发放的授权，避免同时使用两套脚本。升级本项目时，仍有效的 `ai-readonly` 租约会保留至回收，不会接管其他同名系统账号。
2. 在现有 Logto 新建 Traditional Web 应用，回调填 `https://ssh.qzym.top/auth/callback`。准备 issuer（通常以 /oidc 结束）、应用 ID、密钥、允许登录的用户 sub。建议在 Logto 强制 MFA。登录直接使用 OIDC，不依赖 qzym-auth-bridge。首次创建成员表时，将 ADMINS 中的 ID 设为初始管理员。之后以管理库角色为准，修改 .env 不会重置成员权限。登录会话有效一小时。Logto 侧禁用用户不会主动撤销已发放的项目会话，紧急撤权请在用户管理中同时设为禁止访问。
3. 解析 ssh.qzym.top，在 1Panel 新建独立静态网站并开启 HTTPS，记下**宿主机实际网站根目录**。不可与项目目录互相包含。若已有首页，首次发布会要求输入域名确认接管，并保留 .runtime/original-index.html。脚本添加带哈希的 assets 文件，最后原子替换 index.html。保留其他站点文件。
4. 使用 root 将代码克隆到独立目录，目录及上级不要给不可信用户写权限。下面的仓库地址需要替换为实际地址。若复制了源码压缩包，没有 Git 远程时用 publish 更新。

```bash
git clone <GitHub仓库地址> /usr/code/qzym-ssh
cd /usr/code/qzym-ssh
bash deploy.sh
bash deploy.sh status
```

脚本询问站点目录、Logto 配置及管理员 ID，自动生成 Session 密钥并将配置写入 .env。使用简单 KEY=value 文本，不加引号，多个管理员用英文逗号分隔。保留首次配置，后续不会轮换密钥。项目内 .runtime 和 backups 只供运行和运维使用，不应进入 Git、网站或公共文件服务。

### 1Panel 站点和编排

在 HTTPS server 块合并 [ops/openresty.conf](ops/openresty.conf)，避免重复创建 location /。保存前执行面板的配置检测。必须转发 /auth/、/api/ 和 /socket.io/，覆盖客户端传入的 X-Forwarded-Proto。代理日志建议隐藏认证回调查询串。

- OpenResty 在宿主机或 host 网络时，使用模板的 127.0.0.1:18301。端口冲突可调整 .env 中 PORT 并同步修改代理。
- OpenResty 使用 1panel-network 桥接网络时，首装网络问题选 y，并把模板中两个上游都改成 qzym-ssh-backend:3000。后端重建后若代理仍缓存旧地址，请重新加载 OpenResty。只将可信容器加入同一网络。
- 固定编排名 qzym-ssh，容器 qzym-ssh-backend，使用根目录 docker-compose.yml；桥接模式还要叠加 ops/panel-network.yml。脚本通过 Compose CLI 管理，不修改 1Panel 数据库。容器页可用于状态、日志、重启。外部编排是否可直接编辑取决于面板识别，避免在面板另建同名项目。日常更新走部署脚本。
- SQLite 是文件数据库。管理页面的系统设置提供占用、策略和管理库检查。两个库不依赖 1Panel 数据库实例。可在面板计划任务使用 `cd /usr/code/qzym-ssh && bash backup.sh`，执行身份为 root，路径按实际修改。

## 从旧白名单升级及用户管理

已部署过的站点先运行 `bash backup.sh`，再运行 `bash deploy.sh`。旧版 ADMINS 中的所有 ID 首次升级时保留管理员权限。管理员可在「用户管理」搜索目录并选择角色。成员数据与昵称保存于 main.db，备份会包含这些记录。切换版本前请确认管理员能登录。回退旧版会重新使用旧白名单。

浏览整个 Logto 租户需要在 Logto 控制台创建独立的 Machine-to-machine 应用，授予包含 Logto Management API 用户读取权限的机器角色。在项目根目录运行 `bash deploy.sh directory`，按提示填写机器应用 ID、密钥和权限范围。建议使用 read:users。旧版控制台若只有 all，该权限可管理整个租户，需要谨慎评估后显式输入，程序不会自动请求升权。默认使用自托管租户的资源标识 https://default.logto.app/api 。[Logto 机器应用文档](https://docs.logto.io/zh-CN/integrate-logto/interact-with-management-api)

- 机器凭据仅放在服务器，使用独立应用，勿填入网页应用密钥。未配置或服务不可达时保留本地成员列表，普通登录不依赖目录服务。
- 「角色权限」管理项目内的访问规则，「用户管理」给每位用户分配一个角色。「禁止访问」是固定停用状态，未分配角色的 Logto 用户默认禁止登录。
- 侧栏优先显示项目昵称，留空或点击「恢复默认」后依次使用 Logto 昵称、姓名、用户名。都没有时显示「未设置昵称」。点击显示名称可编辑，修改仅保存在本站。登录时读取 Logto 资料，旧会话可用已配置的机器应用补查本人资料。若更改了 Logto 昵称，请重新登录刷新。
- 「账号与安全」在新标签页打开 [Logto 账号安全中心](https://auth.qzym.top/account/security)。
- 「仅退出本站」只结束本项目会话。「统一退出」先退出本站，再由浏览器访问认证桥的 `https://zhou.qzym.top/auth/logout`，撤销该浏览器的共享会话。共用该会话的项目在下次复核时生效。其他独立会话和其他设备不在此范围。若认证桥不可达，只有本站退出生效。
- 从本站退出页再次点击登录时，会请求 Logto 重新验证身份。
- 运行概览的登录趋势可选择近 1 小时、6 小时、24 小时、7 天、30 天或自定义起止时间，支持自动或指定统计间隔。按浏览器本地时间显示，查询含开始、不含结束。首尾统计段可能不完整。每次最多约 1500 个统计段，历史数据受保留策略影响，无事件的时段显示为零。上方统计始终为最近 24 小时。

### 配置角色权限

升级自动在管理库中创建角色表，保留成员关系和原有访问范围。管理员初始拥有全部权限，运维员可查看概览、查看会话和断开普通会话，审计员可查看概览、会话、审计记录及日志并查看和导出录像，观察员可查看概览和会话。四个内置角色都能编辑权限和恢复默认值。

1. 打开「角色权限」，选择已有角色或点击「新建角色」。可用「复制」从已有权限开始。自定义角色可改名，删除前需先转移所有成员。
2. 按组勾选权限。勾选操作会联动前置权限，取消前置项会一并取消依赖项。橙色图标标记敏感权限。延长、重置或回收现有 sudo 授权还需要「授予 sudo 权限」。
3. 保存后在「用户管理」分配角色。角色变更记录在操作日志，受影响成员需要重新登录。已打开的其他编辑页面需要刷新后再保存。

「查看用户与角色」允许读取 Logto 目录和项目角色。「分配成员角色」允许在本人权限范围内调整他人的角色，不能调整拥有额外权限的账号。「管理角色权限」可以修改角色定义和授予全部权限，只应交给可信管理员。不能修改自己的角色归属，也不能移除自己所在角色的权限管理能力。

### 临时授权

- 在「临时授权 → 新建授权」选择普通或 sudo，单次创建 1 至 10 个账号，同批共用时长和用途，总计最多托管 50 个。每行可单独指定用户名，留空从 `ai-001` 顺序分配并跳过占用项。用户名以小写字母开头，仅限小写字母、数字、短横线和下划线，最多 31 位。拒绝接管现有用户、同名组和家目录。密码各自独立，只在创建或重置成功时返回一次。不要在用途中写密码。
- 搜索用户名或用途，逐个查看详情、延长、重置密码或回收。管理权限适用于对应类型的全部托管账号。Agent 按授权编号和主机 UID 核验账号，普通账号创建、延期、重置前检查用户组和 sudo 规则。批量失败会尝试停用本批已建账号，待回收项由定时任务重试。请求超时后先刷新列表核实。
- 「角色权限 → 临时授权」分别配置查看、普通创建、sudo、自定义用户名、批量创建、延期、重置和回收。自定义和批量至少需要一种创建权限。批量权限控制单次请求的数量，只有普通创建权限也能逐次创建。升级时仅给原先已有创建权限的内置管理员补充自定义和批量权限，其他角色需手动勾选。项目角色变化不会撤销已经签发的 SSH 账号，紧急撤权需另行回收。
- 主机管理员可用 `qzym-ai-access status` 查看列表，`qzym-ai-access on 30` 自动命名，`qzym-ai-access on 30 dev-one` 指定名称，`qzym-ai-access on-admin 15` 创建 sudo 账号，`qzym-ai-access off dev-one` 回收指定账号。省略回收目标只匹配旧版 `ai-readonly`。切回单账号旧版前务必回收所有新授权，旧版定时器无法处理多账号租约。

## 部署影响与运行数据

| 路径 | 内容 |
|---|---|
| qzym-ssh-frontend | Vue 3、Element Plus、ECharts、xterm.js |
| qzym-ssh-backend | Express、Socket.IO、OIDC、Python Agent |
| .runtime/database/main.db | 管理操作与本地登录会话，目录挂载到 /data |
| .runtime/host/events.db | 审计事件、终端输出和时序、录制策略 |
| .runtime/host/socket | 仅此目录只读挂载到容器 /ipc，Unix Socket 按组授权 |
| .runtime/host/grants.json、lease.json | 托管账号及下一个编号、旧版单账号租约，不从备份恢复 |
| .runtime/releases | 各发布版本的静态资源和 Agent 文件 |
| .runtime/rollback | 更新前管理库快照及上一版本标识 |
| .runtime/backend.env | 从 .env 生成的容器变量 |
| backups | tar.gz 和独立校验文件 |

部署会在缺失时安装 tlog、auditd、cron、sudo，安装 /opt/qzym-ssh、/var/lib/qzym-ssh 链接、/usr/local/sbin/qzym-ai-access、/etc/profile.d/qzym-ssh.sh、/etc/audit/rules.d/85-qzym-ssh.rules 及 qzym-ssh-agent.service、qzym-ssh-expire.service 和 .timer。不会修改 sshd_config、重启 SSH、放开密码认证或调整防火墙。若系统策略禁止密码登录，生成的密码不能越过该策略。容器以 27183:27183 运行，该数字身份须空闲。Agent 以 root 接收受限操作，拥有此 Socket 的进程可操作临时账号，包括授予 sudo，后端和登录凭据应按高权限资产保护。

部署后先从浏览器检查登录、会话详情和 Agent 状态。启用录制前请告知相关人员并在保留救援连接的情况下用第二个会话验证。若出现录制兼容问题，现有管理连接可先执行 `rm -f /run/qzym-ssh-record` 停止为新会话套用录制，再从页面关闭持久化策略。已启动的录制会持续到会话结束。

## 管理与审计边界

- 会话来源为 systemd-logind 标记为 sshd 或 sshd-session 的会话，详情显示关联终端进程。无 PAM、复用连接、转发、部分 SCP/SFTP 可能无法独立列出。按用户或 IP 过滤后可多选断开，root 需要再次确认。没有 Web SSH 输入功能。
- 页面默认 60 分钟，命令行默认 2880 分钟，剩余授权最长 7 天。到期检查约每 10 秒一次，开机补查，独立于 Web 和 Agent 主进程，chage 按日兜底。回收会禁用密码、过期账号、结束用户进程并移出 sudo/docker。新账号还会改用 nologin。仅检查密钥、任务和用户服务，不删除用户和家目录。定期核查停用账号及磁盘用量。普通模式仍有文件写权限。sudo 能改动系统，回收不能撤销既往操作或已脱离用户的特权进程。
- 默认录制初始关闭。在系统设置中可为包括 root 在内的本机 Bash 账号选择跟随默认、单独开启、单独关闭。保存后对经过 /etc/profile.d 的新 SSH 交互式 Bash 登录生效，不影响已建立的终端。使用 tlog journal 输出，默认不采集隐藏按键，终端已回显的文本仍可能含敏感数据。Bash 提示符钩子提供尽力而为的退出状态，可被用户覆盖。播放器按时序播放文本和窗口变化，支持倍速、定位、跟随最新。界面列出最近 300 条。在线会话的实时旁观和历史录像默认以文本显示完整过程，按首次采集时间及片段偏移估算每行时间，输出约每秒追加，另有系统采集延迟。超长记录会占用浏览器内存。二进制流、其他 Shell 和非交互式输出不保证回放。root 可干预本机记录。
- auditd 规则覆盖有登录 UID 的 64 位 execve/execveat 以及 /etc/ssh、/etc/sudoers 的写入或属性事件。可能包含本地登录活动。项目仅摘录程序、用户、终端和系统调用信息，无法从启动成功判断最终退出码，也不采集完整参数或文件内容差异。底层 auditd 原始日志可能包含参数。日志采集依赖常规 audit.log 格式，Agent 停机期间可能缺失。登录趋势来自 journald。
- 审计库默认保留 30 天，目标上限 20480 MB，至少留 1024 MB，约每 30 秒清理。优先删除过期和较早结束的录像，仍不足时清理旧事件或暂停写入，可能短暂越限。此设置不管理系统 journal、audit.log、管理操作日志、历史版本、备份或镜像。请单独配置系统日志轮转和磁盘监控。

## 录像查看与导出

拥有「实时旁观与录像回放」权限的成员可从「在线会话 → 实时旁观」或「终端录像」打开播放器。默认的「智能过程」合并可识别的连续进度刷新，包括 Docker Compose、BuildKit、Git、npm、apt、wget 和 curl。点击带行数的摘要可查看每次刷新，展开时暂停跟随最新。遇到警告、错误或未识别的输出时保留原行。「原始过程」显示所有文本刷新。「终端回放」按时序还原终端画面。文本模式会移除终端控制序列，时间由录像起点和输出偏移估算。

另有「导出录像」权限时，右上角「导出」提供三种文件，均使用浏览器时区和 UTF-8 编码。

- 智能过程 TXT 适合阅读。连续刷新之间最多可隔三行空白，普通文本、警告和错误会中断合并。Docker Compose 交替刷新时按容器分别展示最新状态和时间。BuildKit 输出 FINISHED 后只显示构建摘要，未完成的构建仍保留最后一轮步骤。
- 原始过程 TXT 逐行保留全部已采集的文本刷新。需要核对原文时请使用此格式或展开 HTML。
- 完整过程 HTML 可离线查看，在深色界面点击摘要展开明细。无需脚本或外部资源。

后端按导出请求到达时已入库的最后一帧固定范围，分页读取整条录像。在线快照不含尚未采集的内容。导出按录像编号、操作者和格式记录在操作日志中。新录像尽可能记录 SSH 来源和终端，旧记录或系统未提供的字段显示「未记录」。导出文件可能含终端回显的敏感信息，请妥善保管。

播放器和后端使用同一个 `qzym-ssh-backend/src/transcript.ts`。前端构建需要保留仓库目录结构，部署脚本已将此文件只读挂载到构建容器。

## 更新、失败与回退

更新在切换版本前会用容器运行身份单独加载候选镜像，在无网络、只读文件系统和内存数据库中检查后端模块与初始化。预检失败时旧服务继续运行。若切换时 Compose 健康检查失败，脚本会尝试在回滚前将最近 100 行容器日志保存为 `.runtime/backend-failure-<发布号>.log`。日志仅限本机管理员查看，分享前请检查并隐藏敏感内容。显示“已恢复旧版本”表示更新未生效，Git 提交号不能单独证明运行版本。可通过 `cat .runtime/active` 核对当前发布号。

`bash deploy.sh` 仅在 GitHub origin 且工作区干净时快进拉取当前分支上游。端口、命名或路径冲突会停止。脚本互斥运行。构建用临时 Node 容器，后端按唯一标签构建。准备完成后更新 Agent，等待容器健康再切换首页。已有版本激活失败时尝试切回旧镜像、Agent 和前端，不能撤销系统包安装、审计规则变更或新写入的业务数据。当前只有初始表结构。以后涉及不兼容迁移前先备份，并在隔离环境演练恢复。

首装中断请排除错误后再次执行部署命令。已有 pending 的未完成首装会重试激活原发布。检查 `journalctl -u qzym-ssh-agent -u qzym-ssh-expire`、`docker logs qzym-ssh-backend`、`systemctl status qzym-ssh-expire.timer`。502 检查 OpenResty 网络和代理地址，认证失败核对 issuer、回调、sub 和 HTTPS 请求头。auditd 规则锁定时应由主机管理员协调加载，不要清空其他项目的规则。

## 备份与灾难恢复

1. 运行 backup.sh。脚本使用 SQLite 在线备份分别快照两个库，清除快照中的登录会话和旧日志游标。两个快照时间可能略有差异。保存 .env、实际运行镜像、当前静态资源、Agent、Compose 副本、版本元数据、架构、表计数和文件 SHA-256。归档完成后重新解包校验，再发布到 backups。直接保存现有镜像，不创建临时镜像，不执行全局 prune。临时容器使用 --rm，临时工作目录随任务退出清理。历史版本、镜像和备份保留，需按需独立归档。
2. 将 tar.gz 和 .sha256 一起下载到独立加密存储。**备份包本身未加密，内含密钥与敏感终端内容。** 校验用于发现损坏，不能证明来源可信。恢复会以 root 安装备份中的 Agent 并加载镜像，只允许使用可信包。
3. 新机器准备基础环境、独立网站和外部 Logto。克隆对应版本项目，上传备份到 backups。先运行 restore.sh --verify 再执行 restore.sh。恢复前不要运行 init。脚本拒绝覆盖已有配置、数据库和发布目录，检查归档路径、校验值及 SQLite 完整性，按需询问新网站路径。原站点目录仍存在时请先核对它是否专用。
4. 同架构加载归档镜像并核对 ID。不同架构尝试从检出的源码重新构建，依赖网络及兼容环境。编排、主机服务和审计模板使用检出版本。恢复后检查 status、HTTPS 登录、审计记录和终端回放。失败时保留原备份及现场，若已写入部分数据，先核对 pending 和服务日志，禁止在非空目录重复强制导入。
5. 不包含系统账号和家目录、系统私钥、云服务器和 1Panel 状态、外部 Logto、DNS、证书、实际反向代理、系统原始日志或其他项目。不会重放临时授权。恢复到已有系统时仍需检查旧账号权限。

## 本地开发与验证

- Node.js 24。在两个项目子目录分别执行 npm ci。前端用 npm run dev 或 npm run build。后端测试执行 npm test，启动需容器环境配置和宿主机 Agent。
- Linux 根目录执行 python3 ops/test_ops.py 和 python3 ops/test_lifecycle.py。使用临时文件、SQLite 及 Unix Socket，模拟 Docker、主机安装和身份变更，不触碰生产环境。
- 构建前端后，装有 Python Playwright 和 Chrome 的环境可执行 python ops/test_ui.py。浏览器使用模拟 API 和临时静态服务。
- 本地未实际运行 Docker、1Panel 或云端 Logto，未修改生产 SSH。上线前应在隔离的 Ubuntu 主机验证 sudo 回收、审计规则、录像、容器健康和整机恢复。
