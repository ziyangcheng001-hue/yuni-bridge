# 屿你桥 Android 客户端

Android 客户端是屿你桥网页的轻量 WebView 容器。首次启动时输入电脑端页面显示的地址，例如 `http://192.168.1.20:53317`；地址会保存在设备本地，之后自动打开。

## 使用

1. 电脑双击项目根目录的 `启动.bat`。
2. 确保手机和电脑连接同一个局域网。
3. 在 Android 客户端输入电脑页面显示的“手机访问地址”。
4. 手机与电脑会互相出现在设备列表中，可以双向发送文件。

若电脑 IP 改变，在 Android 客户端右上角菜单或清除应用数据后重新输入地址。

## 构建

构建依赖必须放在 H 盘：

```powershell
$env:GRADLE_USER_HOME = 'H:\yuni-cache\gradle'
$env:ANDROID_USER_HOME = 'H:\yuni-cache\android'
gradle assembleDebug
```

调试 APK 输出到 `app/build/outputs/apk/debug/app-debug.apk`。
