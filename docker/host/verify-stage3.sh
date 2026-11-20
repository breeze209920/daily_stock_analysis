
#!/bin/bash
set +e

echo "========== [1] FULL docker logs grep: OVERLAP / DB-SYNC / Sync / Failed / DI =========="
docker logs macau-lottery-webapi 2>&1 | grep -Ei "OVERLAP|GUARD|DB-SYNC|SyncLatest|Failed to sync|TrainingAudit|Unable to resolve" | head -80

echo ""
echo "========== [2] LotterySyncService startup and execute logs =========="
docker logs macau-lottery-webapi 2>&1 | grep -i "LotterySyncService\|DB-SYNC" | head -30

echo ""
echo "========== [3] CCGoinProxyService OVERLAP + 缓存完整输出 ========="
docker logs macau-lottery-webapi 2>&1 | grep "CCGoinProxy" | head -40

echo ""
echo "========== [4] DB: Macau5Min 最近30期 IssueNumber (查259格式) ========="
sqlite3 -header -column /root/VotingSystem-clean.db "
SELECT li.Id, li.IssueNumber,
       substr(li.IssueNumber, length(li.IssueNumber)-2) as short3,
       substr(li.IssueNumber, length(li.IssueNumber)-5) as short6,
       li.WinningNumbers, li.CreatedAt, li.DrawTime, li.IsActive
FROM LotteryIssues li
JOIN LotteryTypes lt ON lt.Id=li.LotteryTypeId
WHERE lt.Code = 'Macau5Min'
ORDER BY li.Id DESC
LIMIT 30;"

echo ""
echo "========== [5] DB: Macau5Min 短期号(后3位)重复（即 '259'问题） ========="
sqlite3 -header -column /root/VotingSystem-clean.db "
SELECT short_suffix as suffix, COUNT(*) as dups, GROUP_CONCAT(li.Id) as ids, GROUP_CONCAT(li.IssueNumber) as issue_keys
FROM (
    SELECT li.Id, li.IssueNumber,
           CASE WHEN length(li.IssueNumber) >= 3 THEN substr(li.IssueNumber, length(li.IssueNumber)-2) ELSE li.IssueNumber END AS short_suffix
    FROM LotteryIssues li
    JOIN LotteryTypes lt ON lt.Id=li.LotteryTypeId
    WHERE lt.Code='Macau5Min'
)
GROUP BY short_suffix
HAVING COUNT(*) > 1
ORDER BY dups DESC, short_suffix DESC
LIMIT 30;"

echo ""
echo "========== [6] 每彩种最近最新期号 + IssueNumber格式样例 ========="
sqlite3 -header -column /root/VotingSystem-clean.db "
SELECT lt.Code,
       MAX(CAST(CASE WHEN length(li.IssueNumber)>=3 THEN substr(li.IssueNumber, length(li.IssueNumber)-2) ELSE '0' END AS INTEGER)) as max_short,
       COUNT(*) as cnt,
       (SELECT li2.IssueNumber FROM LotteryIssues li2 WHERE li2.LotteryTypeId=lt.Id ORDER BY li2.Id DESC LIMIT 1) as latest_issue_format
FROM LotteryIssues li
JOIN LotteryTypes lt ON lt.Id=li.LotteryTypeId
GROUP BY lt.Id
ORDER BY lt.Code;"

echo "========== FINISHED =========="
