import re

file_path = "apps/dsa-web/src/components/dashboard/T0TradingPredictionDock.tsx"
with open(file_path, "r") as f:
    content = f.read()

old_code = """                          try {
                            if (pred.id) {
                              await lockedStocksApi.deleteStock(pred.id).catch(() => {});
                            }
                            useT0Store.getState().removeT0(pred.code);
                            await Promise.all([mutatePred(), mutateSettle()]);
                          } catch (_err) {
                            /* ignore */
                          }"""

new_code = """                          try {
                            if (pred.id) {
                              if (pred.is_locked_stock) {
                                await lockedStocksApi.deleteStock(pred.id).catch(() => {});
                              } else {
                                await t0PredictionDockApi.deletePrediction(pred.id).catch(() => {});
                              }
                            }
                            useT0Store.getState().removeT0(pred.code);
                            await Promise.all([mutatePred(), mutateSettle()]);
                          } catch (_err) {
                            /* ignore */
                          }"""

if old_code in content:
    content = content.replace(old_code, new_code)
    with open(file_path, "w") as f:
        f.write(content)
    print("Patched successfully")
else:
    print("Old code not found")
