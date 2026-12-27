# Thay thế C# theo mẫu

## Named arguments bằng Roslyn

Thêm tên tham số, kiểm tra hoặc xóa tên trong lời gọi method và constructor
của project C#. Bỏ `--file` để xét tất cả file được biên dịch. Có thể lặp
`--file` để chọn nhiều file.

```powershell
xanylizer replace --named-arguments check --project .\App.csproj
xanylizer replace --named-arguments add --project .\App.csproj --file Example.cs --preview --diff
xanylizer replace --named-arguments remove --project .\App.csproj --file Example.cs --preview --diff
```

Sau khi xem diff, thay `--preview` bằng `--apply` và hash được in ra.
`check` chỉ đọc và liệt kê vị trí, tên đối số. `add` thêm tên cho đối số
chưa có tên. `remove` chỉ xóa khi thứ tự đối số khớp thứ tự tham số.
Ví dụ `M(1, 2)` thành `M(first: 1, second: 2)` và có thể đổi lại.

Công cụ bỏ qua lời gọi không phân giải được, đối số `params`, tên sai thứ tự
khi xóa và trường hợp có chú thích không thể giữ an toàn. Roslyn kiểm tra lại
overload và biên dịch trước khi ghi. Project phải biên dịch được. Dùng build
và kiểm thử của project đích để xác nhận hành vi.

## Template Replace bằng Roslyn

Liệt kê rule C# khả dụng:

```powershell
xanylizer replace --list-rules
```

Preview một file hoặc thư mục trong project. Preview không ghi file:

```powershell
xanylizer replace --template-rule ObjectInitializerToAssignments --project .\CreateModel.csproj --file Forms\CreateMode.Layout.cs --preview --diff
xanylizer replace --template-rule ObjectInitializerToAssignments --project .\CreateModel.csproj --directory Forms --preview --diff
```

Đưa hash từ preview vào `--apply` để ghi thay đổi:

```powershell
xanylizer replace --template-rule ObjectInitializerToAssignments --project .\CreateModel.csproj --file Forms\CreateMode.Layout.cs --apply HASH
```

Rule chỉ mở rộng một local declaration với một biến và các phép gán đơn giản tới property có setter thường. Giữ constructor, thứ tự phép gán, biểu thức RHS, kiểu khai báo và newline file. Roslyn compilation kiểm tra kết quả trước khi ghi. Báo cáo nêu số file, vị trí chuyển đổi, số vị trí bỏ qua và lý do.

Bỏ qua collection/nested initializer, required/init-only property, comment ngoài biểu thức RHS, member không resolve, kiểu lỗi và declaration không thể mở rộng thành statements. Rule chỉ sửa local declaration trực tiếp; báo riêng field/property initializer và object creation không độc lập.

Kiểm thử integration cần DLL đã build:

```powershell
$env:XANYLIZER_TEST_DLL = (Resolve-Path .\tools\Xanylizer\bin\Debug\net9.0\Xanylizer.dll).Path
python -m unittest tools\Xanylizer\test_safe_replacement.py
```

Từ 4.11.0, Cloud và Local dùng cùng lệnh Python. Hai lệnh `replace` và `align` cần
Python 3.11+ và hai gói Tree-sitter. Chạy từ thư mục gốc repo.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    python -m pip install -r tools/Xanylizer/requirements-pattern.txt
    if ($LASTEXITCODE -ne 0) { throw 'Install failed' }
    python tools/Xanylizer/xanylizer.py replace --search '$value$.ToText()' --file src/Presentation/WinForms/MyControl/BaseControl/CustomControl/MultiCurency.cs
    if ($LASTEXITCODE -ne 0) { throw 'Search failed' }
}
```

Chỉ dùng dấu nháy đơn quanh mẫu trong PowerShell để giữ các ký tự `$`.
Bỏ `--replace` để tìm và trả về JSON. Có thể lặp `--file` để chọn nhiều tệp.
Phạm vi mặc định giống [align](README.md#căn-cột-c-tự-động). Với Star.csproj,
chỉ xét các tệp Git theo dõi trong danh sách Compile. Dùng `--all-tracked` để mở rộng phạm vi.
Cloud chỉ có một phần repo cần `xanylizer.py`, `replace_pattern.py`, `replace_code.py`,
hai gói đã cài và các tệp C# được chọn. Dùng `--root` để chọn thư mục dự án.

```powershell
python tools/Xanylizer/xanylizer.py replace --search '!string.IsNullOrEmpty($value$)' --replace '$value$.NotNull()' --preview
```

```powershell
python tools/Xanylizer/xanylizer.py replace --search '$table$.Primary.Name' --replace '$table$.PrimaryName' --preview
```

Xem diff, rồi thay `--preview` bằng nguyên dòng `--apply` kèm mã SHA-256 vừa in.
Mặc định chỉ xem trước. Nếu nội dung dự kiến ghi hoặc dữ liệu đầu vào của tệp
sắp sửa thay đổi, phải xem lại diff. Tệp không có thay đổi sẽ không được ghi.
Lệnh dừng nếu các vùng thay thế chồng nhau hoặc bộ phân tích báo lỗi cú pháp.
Chạy build và kiểm thử sau khi áp dụng. Công cụ không tự commit hoặc push.

| Mẫu | Ý nghĩa |
| --- | --- |
| `$value$`, `$table$`, `$expression$` | Một nút cú pháp tại vị trí tương ứng |
| `$identifier$` | Một tên đơn |
| `new $type$($arguments$)` | Kiểu và toàn bộ danh sách đối số, kể cả rỗng |
| `if ($condition$) $statement$` | Một câu lệnh hoặc một khối lệnh, không thêm dấu chấm phẩy sau biến mẫu |

Biến lặp lại phải khớp cùng nội dung. Mẫu phải là một biểu thức hoặc một câu lệnh
có cấu trúc bao ngoài. Tìm kiếm phân biệt hoa thường. Chú thích chen giữa các
thành phần có thể ngăn khớp. Không đối chiếu nội dung văn bản của chuỗi và chú thích
với biểu thức. Mã nằm trong nhánh tiền xử lý có thể được nhận dạng kể cả khi
nhánh đó không được biên dịch. Kiểm tra diff cho từng cấu hình liên quan.

## Lọc kiểu Roslyn

Thêm `--type table=Star.Table` khi cần giới hạn biến mẫu. Dùng đúng tên kiểu được
ghi trong index của dự án. Chỉ hỗ trợ tên đơn, truy cập thành viên và lời gọi
có kiểu tham chiếu đã được Roslyn ghi nhận. Không suy đoán nếu thiếu dữ liệu.
Để dùng trên máy chỉ có một phần repo, xuất kiểu từ bản Git sạch với index mới
ra một tệp chưa tồn tại bên ngoài dự án.

```powershell
python tools/Xanylizer/xanylizer.py replace --export-types ../star-types.json --file src/Infrastructure/DataAccess/Tables/Schema/DataEngine.Method.cs
```

Trên Cloud, đặt tệp JSON cạnh thư mục dự án và dùng cùng nội dung nguồn, kể cả
BOM và kiểu xuống dòng. Nếu có đầy đủ repo sạch và index mới, có thể bỏ `--types`.

```powershell
python tools/Xanylizer/xanylizer.py replace --search '$table$.Primary.Name' --replace '$table$.PrimaryName' --file src/Infrastructure/DataAccess/Tables/Schema/DataEngine.Method.cs --type table=Star.Table --types ../star-types.json --preview
```

Bộ lọc kiểm tra kiểu của biến mẫu tại vị trí tham chiếu. Tree-sitter kiểm tra
cú pháp, còn việc xác nhận overload, hành vi khi chạy và tính hợp lệ của mã mới
cần trình biên dịch và kiểm thử. Với Xanylizer.Tool đã cập nhật, có thể dùng
`xanylizer replace` thay cho `python tools/Xanylizer/xanylizer.py replace`.

## Thay văn bản trực tiếp

Run `python tools/Xanylizer/replace_code.py` from the project root with Python 3.9+.
File mode also works in a partial Cloud workspace with just the script and the named files.
Use UTF-8 JSON, either a plan path or `-` for stdin. Keep plans outside the Git checkout
when checking index freshness. Use `--root` to specify a different project root.

Example for a disposable file named `Example.cs` containing `var name = Table.Primary.Name;`.

```json
[
  {"file":"Example.cs","old":"Table.Primary.Name","new":"Table.PrimaryName","count":1}
]
```

1. Save the array as `changes.json`. Add one entry per replacement and file.
2. Run `python tools/Xanylizer/replace_code.py changes.json` and review the unified diff.
3. Append the exact final `--apply` line and digest to the same command to write.
   Changes to any input or output file content invalidate that preview.
4. Inspect the resulting diff, run the affected build and tests, then refresh the index.
   The script performs no build, commit or push.

For a single declaration, replace the file field with a symbol field such as
`"symbol":"Star.Connection.DataEngine#1"`. Obtain the current exact ID from
`python tools/Xanylizer/query_index.py members Star.Connection.DataEngine --detail`.
IDs are index-specific. Regenerate symbol plans after reindexing. This mode requires
a clean Git project, query_index.py and a fresh Roslyn V2 index with one source span
for the chosen ID. Only text inside that declaration is considered. References in
other methods are unchanged.

Matches are literal, case-sensitive and non-overlapping, including comments, strings
and substrings of larger names. This is not a semantic rename. Each positive count
must match exactly. Edits use original positions, so replacements never cascade.
Use JSON newline escapes for multiline edits. Files must be UTF-8 with consistent
LF or CRLF. Existing BOM, newline style and permission bits are preserved.
Use regular files within the project. Avoid concurrent writes. The tool stages all
files before replacing them individually and attempts rollback on write failure.
A process crash can leave a partially applied batch.

Run tests with `python -m unittest discover -s tools/Xanylizer -p test_replace_code.py`.

## Bỏ GetObjectValue bằng Roslyn

Chế độ này cần Xanylizer.Tool 4.13.0 và project C# đã restore.
Roslyn xác nhận đúng `System.Runtime.CompilerServices.RuntimeHelpers.GetObjectValue`.
Chỉ bỏ lời gọi khi kết quả được ép sang lớp, mảng hoặc delegate, trực tiếp
hoặc qua biến `object` được trả về ngay ở câu lệnh kế tiếp. Các kiểu
`object`, interface, struct và kiểu tham số chưa xác định được giữ lại.

```powershell
xanylizer replace --safe-get-object-value --project BMS/BMS.csproj --preview
```

Thêm `--diff` để xem từng vị trí hoặc `--file src/Example.cs` để giới hạn
theo đường dẫn tương đối với project. Thay `--preview` bằng `--apply` và
mã SHA-256 được in ra để ghi. Công cụ kiểm tra lỗi biên dịch của cấu hình
Debug trước khi ghi. Hãy build và chạy test của project sau khi áp dụng.
Lệnh này dùng trình thực thi .NET Xanylizer, không dùng Python trực tiếp.
