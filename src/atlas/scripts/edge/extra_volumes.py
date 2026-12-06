import glob, json, os

proj_dir = "/home/dsa/GNS3/projects/d4b3366a-40c6-44d0-9533-e1d0767aceb7"
f = glob.glob(f"{proj_dir}/*.gns3")[0]

with open(f, "r") as fp:
    data = json.load(fp)

print("--- LÍNEAS PARA /etc/fstab ---")
for node in data["topology"]["nodes"]:
    props = node.get("properties", {})
    if "vllm" in props.get("image", ""):
        props["extra_volumes"] = ["/home/dsa/.cache/huggingface"]
        target = f"{proj_dir}/project-files/docker/{node[\"node_id\"]}/home/dsa/.cache/huggingface"
        os.makedirs(target, exist_ok=True)
        print(f"# Nodo: {node[\"name\"]}")
        print(f"/home/dsa/.cache/huggingface {target} none bind,nofail 0 0")

with open(f, "w") as fp:
    json.dump(data, fp, indent=4)
