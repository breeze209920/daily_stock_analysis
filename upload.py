import subprocess
import base64
import sys

def upload_in_chunks(filepath, remote_path):
    # Base64 encode the file locally
    with open(filepath, 'rb') as f:
        data = f.read()
    
    b64_data = base64.b64encode(data).decode('utf-8')
    
    # Chunk size in bytes for base64 string
    chunk_size = 64 * 1024 # 64KB chunks
    
    # First, clear the remote file
    clear_cmd = ["sshpass", "-p", "Ljfluojinfu99", "ssh", "-o", "StrictHostKeyChecking=no", "root@47.236.85.107", f"echo -n '' > {remote_path}.b64"]
    subprocess.run(clear_cmd, check=True)
    
    total_chunks = (len(b64_data) + chunk_size - 1) // chunk_size
    print(f"Total chunks: {total_chunks}")
    
    for i in range(total_chunks):
        chunk = b64_data[i*chunk_size : (i+1)*chunk_size]
        
        # Write chunk to temporary local file
        with open("chunk.tmp", "w") as f:
            f.write(chunk)
            
        # Send chunk using SSH
        cmd = ["sshpass", "-p", "Ljfluojinfu99", "ssh", "-o", "StrictHostKeyChecking=no", "root@47.236.85.107", f"cat >> {remote_path}.b64"]
        with open("chunk.tmp", "r") as f:
            result = subprocess.run(cmd, stdin=f)
            
        if result.returncode != 0:
            print(f"Failed at chunk {i}")
            sys.exit(1)
        print(f"Uploaded chunk {i+1}/{total_chunks}")
        
    # Decode on remote
    print("Decoding on remote...")
    decode_cmd = ["sshpass", "-p", "Ljfluojinfu99", "ssh", "-o", "StrictHostKeyChecking=no", "root@47.236.85.107", f"base64 -d {remote_path}.b64 > {remote_path} && rm {remote_path}.b64"]
    subprocess.run(decode_cmd, check=True)
    print("Done!")

if __name__ == "__main__":
    upload_in_chunks("/Users/apple/代码仓库/daily_stock_analysis_clean/update_files.tar.gz", "/root/daily_stock_analysis/update_files.tar.gz")
