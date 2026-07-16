[README.md](https://github.com/user-attachments/files/30072701/README.md)
# 屿你桥

屿你桥是一套局域网双向文件传输工具。电脑运行一个轻量 Python 服务，手机、平板和其他电脑通过浏览器或 Android 客户端加入；设备会自动出现在彼此的列表中。

## 直接使用

1. 双击 `启动.bat`。
2. 电脑浏览器会自动打开 `http://127.0.0.1:53317`。
3. 手机连接同一 Wi-Fi，打开电脑页面显示的“手机访问地址”。
4. 选择设备和文件后发送；接收端在“收件箱”下载或删除。

电脑收到的文件会持久保存在 `received/日期/传输编号/`。移动设备的待下载文件保存在 `received/.device-inboxes/`，服务重启后仍然存在。

如果手机无法访问，请允许 Python 通过 Windows 防火墙的“专用网络”，并确认 Wi-Fi 没有启用客户端隔离。

## 远程模式

1. 双击 `远程启动.bat`，等待窗口显示 `trycloudflare.com` 公网地址。
2. 将公网地址发给另一台设备；手机可使用移动数据或任意 Wi-Fi。
3. 手机首次打开会要求六位配对码，输入电脑页面或启动窗口显示的一次性代码。
4. 配对成功后会建立临时远程会话，配对码立即自动更换。

公网地址是临时 Quick Tunnel，关闭远程启动窗口后立即失效，下次启动会生成新地址。远程设备停止活动超过 10 分钟后会话和授权会自动删除，再次访问必须重新输入配对码。活动会话仅以 SHA-256 凭证摘要保存，不会保存明文密钥。

## Android APK

可安装包位于 `打包文件/屿你桥-手机端-v2.1.apk`。首次打开 APK 时，输入电脑页面显示的局域网地址或公网地址。按 Android 返回键回到地址设置页，可在电脑 IP 变化后重新连接。

## 已实现

- 电脑、手机和平板双向发送
- 局域网设备自动注册、心跳与离线剔除
- 多文件、文件夹相对路径和中文文件名
- 真实上传进度、失败提示和目标离线校验
- 持久化收件箱、逐文件下载和整批删除
- 设备名称修改、移动端适配和 PWA 外壳
- Android 文件选择、地址保存与外部下载
- 路径清理、接收端鉴权和 8 GB 单次上传限制

## 验证

```powershell
python -m unittest discover -s tests -v
node --check js/app.js
python -m py_compile backend/server.py
```

Android 构建工具和全部下载缓存位于 `H:\yuni-cache`。项目通过 `android/local.properties` 使用 H 盘 SDK。

顶部 Liquid Glass 切换控件参考了 [kevinbism/liquid-glass-effect](https://github.com/kevinbism/liquid-glass-effect) 的纯 CSS 玻璃层次思路（MIT License），并针对本项目重写为双段液态滑块。

---

# 屿你桥

Czy — 14岁少年极客 · 湖北十堰

## License | 授权协议

This project is released under the MIT License. You may freely develop, modify, or distribute derivative work, provided that the original copyright notice is retained.

本项目采用 MIT 许可证开源。你可以自由进行二次开发、修改或分发，但必须在衍生项目中保留原作者的版权声明。

## Disclaimer | 郑重声明

This project is provided solely for technical exchange and open-source learning. It must not be used for commercial or private purposes that violate laws, regulations, or public morality.

本项目仅供技术交流与开源学习使用，严禁将其用于任何违反法律法规及公序良俗的商业或私人用途。

## Support | 赞助支持

If you support the open-source vision of YuNi Bridge and would like to support its future development, donations through the channels below are welcome.

如果你认可屿你桥的开源设计理念并希望支持后续发展，欢迎通过下方渠道提供赞助。

**USDT**

- TRC20: `TBQ7mRU18cEKv1ABwwSbNrgyyBhczAtGks`
- BSC: `0xfa21c5a56231680a0b655c3be9d81242764f7c21`
- Or: `603900587-05DBF42A-FBB1-42F4-9740-0119856f7AE1`

<img width="1242" height="1686" alt="收款码" src="https://github.com/user-attachments/assets/bb9c5653-5a84-44d3-b92e-5e5bea1588fe" />
