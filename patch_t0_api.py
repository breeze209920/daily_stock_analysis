import re

file_path = "apps/dsa-web/src/api/t0PredictionDockApi.ts"
with open(file_path, "r") as f:
    content = f.read()

new_method = """  deleteSettlement: async (id: number): Promise<{ status: string }> => {
    const res = await apiClient.delete(`/api/v1/shadow-trading/dock/settlements/${id}`);
    return res.data;
  },
  deletePrediction: async (id: number): Promise<{ status: string }> => {
    const res = await apiClient.delete(`/api/v1/shadow-trading/dock/predictions/${id}`);
    return res.data;
  },"""

content = content.replace("  deleteSettlement: async (id: number): Promise<{ status: string }> => {\n    const res = await apiClient.delete(`/api/v1/shadow-trading/dock/settlements/${id}`);\n    return res.data;\n  },", new_method)

with open(file_path, "w") as f:
    f.write(content)
