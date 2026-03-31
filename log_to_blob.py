from azure.storage.blob import BlobServiceClient, BlobType
from datetime import datetime
import os
import pytz
import time


def log_query_to_blob(query: str, total_time:float,insights: str, sql_query: str = None):
    """Logs the query, optional SQL, and insights to a text file in Azure Blob Storage."""
    
    connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
    if not connection_string:
        raise ValueError("❌ AZURE_STORAGE_CONNECTION_STRING not found.")
    ist = pytz.timezone("Asia/Kolkata")
    now = datetime.now(ist)
    timestamp = now.strftime("%Y-%m-%d %H:%M:%S")
    date = now.strftime("%Y-%m-%d")
    blob_name = f"logs_{date}.txt"

    log_entry = f"Timestamp: {timestamp}\n\n"
    log_entry += f"Query:\n{query}\n\n"
    log_entry+=f"Time Taken:\n{total_time}\n\n"
    
    if sql_query:
        log_entry += f"Generated SQL Query:\n{sql_query}\n\n"
    log_entry += f"Insights:\n{insights}\n"
    log_entry += "---------------------------------------------------------------------------------------------------\n\n"
    
    try:
        blob_service_client = BlobServiceClient.from_connection_string(connection_string)
        blob_client = blob_service_client.get_blob_client(container="logs", blob=blob_name)

        if not blob_client.exists():
            blob_service_client.get_container_client("logs").upload_blob(
                blob_name, log_entry.encode("utf-8"), blob_type=BlobType.AppendBlob
            )
            print("✅ Log created as new AppendBlob.")
        else:
            blob_properties = blob_client.get_blob_properties()
            blob_type = blob_properties.get("blob_type")

            if blob_type == "AppendBlob":
                blob_client.append_block(log_entry.encode("utf-8"))
                print("✅ Log entry appended.")
            elif blob_type == "BlockBlob":
                print("⚠️ BlockBlob detected. Replacing with AppendBlob.")
                blob_service_client.get_container_client("logs").upload_blob(
                    blob_name, log_entry.encode("utf-8"), blob_type=BlobType.AppendBlob, overwrite=True
                )
                print("✅ Replaced BlockBlob and appended.")
            else:
                print(f"❌ Unknown blob type: {blob_type}")
    except Exception as e:
        print(f"❌ Error appending to blob: {e}")