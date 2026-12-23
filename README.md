# vscode-config

Cấu hình chung cho VS Code và [RSCode](https://github.com/rokartur/rscode) trên Windows và Linux.

## Máy mới

Cần git, Python 3.9+ và [GitHub CLI](https://cli.github.com) đã đăng nhập (`gh auth login`).

```sh
gh repo clone vscode-config ~/vscode-config
python3 ~/vscode-config/vssync.py setup
```

Trên Windows dùng `python` thay cho `python3`. Cấu hình cũ của máy được chép vào `~/vscode-config-backup` trước khi thay. Nhớ tắt Settings Sync trong VS Code.

## Hằng ngày

Sửa cấu hình trong app như bình thường, rồi chạy `vssync`.

- Hai máy sửa khác chỗ thì tự gộp. Trùng chỗ thì lệnh hỏi chọn bên nào.
- Extension chỉ được cài thêm, không tự gỡ.
- Nhờ Claude Code sửa cấu hình thì sửa xong hook tự chạy `vssync`.

## Mục chỉ dành cho một hệ điều hành

Trong `settings.json` hoặc `keybindings.json`:

```jsonc
// >>> windows
"todo-tree.ripgrep.ripgrep": "C:\\...\\rg.exe",
// <<< windows
```

Trên Linux, các dòng này tự thành chú thích. Dùng `linux` cho chiều ngược lại. Thư mục người dùng được thay bằng `{{HOME}}` trong kho.

## Lưu ý

- Kho công khai: `vssync` từ chối gửi nếu thấy thứ giống khoá, mật khẩu hoặc đường dẫn có tên người dùng.
- Trên Windows, muốn dùng chung VS Code với RSCode thì phải bật Developer Mode.
- RSCode bản Flatpak hoặc Snap để cấu hình ở chỗ khác, chưa được hỗ trợ.
