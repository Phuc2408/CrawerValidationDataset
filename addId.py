
import os
import json
import pandas as pd

def load_metadata_to_dataframe():
    """
    Quét qua các thư mục con, đọc các file.jsonl, xử lý từng dòng
    và tải dữ liệu đã được làm sạch vào một DataFrame Pandas duy nhất.
    """
    # Thay vì một dictionary, chúng ta sẽ xây dựng một danh sách các bản ghi (records).
    # Mỗi bản ghi là một dictionary đại diện cho một hàng trong DataFrame tương lai.
    records = []
    
    input_dir_path = r"E:\Dataset"
    
    print("Bắt đầu tải và xử lý metadata vào DataFrame...")

    try:
        # Giữ nguyên logic duyệt file của bạn vì nó đã rất hiệu quả
        for sub_dir in os.listdir(input_dir_path):
            sub_dir_path = os.path.join(input_dir_path, sub_dir)
            
            if os.path.isdir(sub_dir_path):
                jsonl_files = [f for f in os.listdir(sub_dir_path) if f.endswith('.jsonl')]
                
                for file_name in jsonl_files:
                    file_path = os.path.join(sub_dir_path, file_name)
                    # In ra file đang xử lý để theo dõi tiến trình
                    # print(f"Đang xử lý file: {file_path}")

                    with open(file_path, 'r', encoding='utf-8') as f:
                        for line in f:
                            try:
                                item = json.loads(line.strip())
                                # Áp dụng logic lọc và chọn cột của bạn
                                if item.get('Title') is not None and item.get('Abstract') is not None:
                                    # Tạo một dictionary cho hàng này và thêm vào danh sách records
                                    records.append({
                                        "id_col": item['OpenAlex_ID'],
                                        "article_name_col": item['Title'], # Đổi tên cột để chuẩn bị cho việc join
                                    })
                            except (json.JSONDecodeError, UnicodeDecodeError):
                                # Bỏ qua các dòng bị lỗi, giống như code gốc
                                continue
    except FileNotFoundError:
        print(f"LỖI: Không tìm thấy thư mục tại '{input_dir_path}'. Vui lòng kiểm tra lại đường dẫn.")
        return pd.DataFrame() # Trả về DataFrame rỗng nếu có lỗi

    print("\nĐã xử lý xong. Đang tạo DataFrame cuối cùng...")
    
    # Bước quan trọng: Chuyển đổi toàn bộ danh sách records thành DataFrame
    # chỉ trong một lần gọi. Đây là cách hiệu quả hơn nhiều so với việc
    # nối (append) từng hàng vào DataFrame trong vòng lặp.
    df_B = pd.DataFrame(records)
    
    print(f"Tạo DataFrame thành công với {len(df_B)} bản ghi.")
    return df_B

# Gọi hàm để tạo DataFrame cho File B
df_B = load_metadata_to_dataframe()
from bs4 import BeautifulSoup
def clean_html(text):
    # return " ".join(BeautifulSoup(text, "html.parser").get_text().lower().split(" ")[:6])
    return  BeautifulSoup(text, "html.parser").get_text().lower()
from tqdm import tqdm
tqdm.pandas()

df_B["article_name_col"] = df_B['article_name_col'].progress_apply(clean_html)
# Hiển thị thông tin và 5 dòng đầu của DataFrame để kiểm tra
if not df_B.empty:
    print("\nThông tin DataFrame (File B):")
    df_B.info(memory_usage='deep')
    print("\n5 dòng dữ liệu đầu tiên:")
    print(df_B.head()['article_name_col'].iloc[0])
A = json.load(open('grobid_results.json', "r", encoding="utf-8"))
A = [i for i in A if i["error"] is None and i["target_pdf"] is not None]
df_A = pd.DataFrame(A)
df_A['target_pdf'] = df_A['target_pdf'].str.lower()
print(df_A.head()['target_pdf'])

if not df_A.empty and not df_B.empty:
    print("\nBắt đầu thực hiện join...")
    
    # Đặt cột join làm index cho df_B. Đây là bước xây dựng hash table.
    df_B_indexed = df_B.set_index('article_name_col')[['id_col']]   # giữ đúng cột cần join
    print(df_B_indexed.head())
    # Join df_A với df_B đã được lập index
    # Chúng ta chỉ cần cột 'id_col' từ df_B
    result_df = df_A.join(df_B_indexed, on="target_pdf", how="inner")

    print("Join hoàn tất!")
    print(result_df.head()["id_col"])
    print(len(result_df))
    result_df.to_json("filtered_target_papers.json", orient="records", lines=False, indent=4)
