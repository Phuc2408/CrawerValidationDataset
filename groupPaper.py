import json
import sys
from collections import defaultdict

def group_and_count_citations(input_path, output_path):
    """
    Đọc file JSON, nhóm các object theo trường 'pdf', đếm số lượng object,
    và lưu kết quả vào một file JSON mới.

    Args:
        input_path (str): Đường dẫn đến file JSON đầu vào.
        output_path (str): Đường dẫn để lưu file JSON kết quả.
    """
    # ---- 1. ĐỌC VÀ ĐẾM DỮ LIỆU ĐẦU VÀO ----
    try:
        with open(input_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # Đếm số object ban đầu
        input_count = len(data)
        print(f"✅ Đã đọc thành công file '{input_path}'.")
        print(f"📊 Số lượng object trong file đầu vào: {input_count}")
    except FileNotFoundError:
        print(f"❌ Lỗi: Không tìm thấy tệp '{input_path}'.")
        return
    except json.JSONDecodeError:
        print(f"❌ Lỗi: Tệp '{input_path}' không phải là file JSON hợp lệ.")
        return
    except Exception as e:
        print(f"❌ Đã xảy ra lỗi không xác định: {e}")
        return

    # ---- 2. NHÓM DỮ LIỆU ----
    grouped_data = defaultdict(list)

    for item in data:
        if 'pdf' in item and 'id_col' in item:
            pdf_link = item['pdf']
            id_col = item['id_col']
            grouped_data[pdf_link].append(id_col)

    final_output = []
    for pdf, ids in grouped_data.items():
        final_output.append({
            "pdf": pdf,
            "citation_links": ids
        })
    
    # Đếm số object sau khi đã nhóm
    output_count = len(final_output)

    # ---- 3. XUẤT KẾT QUẢ RA FILE ----
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(final_output, f, indent=4, ensure_ascii=False)
        print(f"✅ Đã lưu kết quả vào file '{output_path}'.")
        print(f"📊 Số lượng object trong file đầu ra: {output_count}")
    except Exception as e:
        print(f"❌ Lỗi: Không thể ghi file vào '{output_path}'. Chi tiết: {e}")


if __name__ == "__main__":
    # Kiểm tra xem người dùng có cung cấp đủ 2 tham số không
    if len(sys.argv) != 3:
        print("Vui lòng cung cấp đầy đủ đường dẫn file đầu vào và file đầu ra.")
        print("👉 Sử dụng: python group_citations.py <file_dau_vao>.json <file_dau_ra>.json")
        sys.exit(1)

    input_file_path = sys.argv[1]
    output_file_path = sys.argv[2]
    
    group_and_count_citations(input_file_path, output_file_path)