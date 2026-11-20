
#!/bin/bash
set +e
DB=/root/VotingSystem-clean.db
BACKUP=/root/VotingSystem-backup.db
cp -L $DB $BACKUP
echo "DB backup: $BACKUP"
echo "DB size before: $(du -h $DB | cut -f1)"

TOTAL=$(sqlite3 $DB "SELECT COUNT(*) FROM LotteryIssues;")
DUP_GROUPS=$(sqlite3 $DB "SELECT COUNT(*) FROM (SELECT 1 FROM LotteryIssues GROUP BY LotteryTypeId, IssueNumber HAVING COUNT(*)>1);")
echo "LotteryIssues total rows: $TOTAL"
echo "Duplicate groups: $DUP_GROUPS"

echo "--- Per-type row counts ---"
sqlite3 -header -column $DB "SELECT lt.Code, COUNT(*) as total FROM LotteryIssues li JOIN LotteryTypes lt ON lt.Id=li.LotteryTypeId GROUP BY lt.Id ORDER BY lt.Code;"

echo "--- Sample dups (top 10) ---"
sqlite3 -header -column $DB "SELECT lt.Code, li.IssueNumber, COUNT(*) as dups FROM LotteryIssues li JOIN LotteryTypes lt ON lt.Id=li.LotteryTypeId GROUP BY lt.Id, li.IssueNumber HAVING COUNT(*)>1 ORDER BY dups DESC, lt.Code LIMIT 10;"

ORPH_BEFORE=$(sqlite3 $DB "SELECT COUNT(*) FROM VoteOptions;")
echo "VoteOptions before: $ORPH_BEFORE"

sqlite3 $DB "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; CREATE TEMP TABLE _keep_ids AS SELECT MIN(Id) AS keep_id FROM LotteryIssues GROUP BY LotteryTypeId, IssueNumber; CREATE TEMP TABLE _del_ids AS SELECT Id AS del_id FROM LotteryIssues WHERE Id NOT IN (SELECT keep_id FROM _keep_ids); SELECT COUNT(*) AS will_delete_li FROM _del_ids; DELETE FROM VoteOptions WHERE LotteryIssueId IN (SELECT del_id FROM _del_ids); SELECT changes() AS deleted_voteopts; DELETE FROM LotteryIssues WHERE Id IN (SELECT del_id FROM _del_ids); SELECT changes() AS deleted_li;"

TOTAL_AFTER=$(sqlite3 $DB "SELECT COUNT(*) FROM LotteryIssues;")
ORPH_AFTER=$(sqlite3 $DB "SELECT COUNT(*) FROM VoteOptions;")
echo "LotteryIssues after: $TOTAL_AFTER (removed $((TOTAL-TOTAL_AFTER)))"
echo "VoteOptions after: $ORPH_AFTER (removed $((ORPH_BEFORE-ORPH_AFTER)))"

sqlite3 $DB "VACUUM;"
echo "DB size after: $(du -h $DB | cut -f1)"

echo ""
echo "=== Stop container ==="
docker stop macau-lottery-webapi
sleep 3

echo "=== Copy new DLL + cleaned DB ==="
docker exec macau-lottery-webapi rm -rf /app/Data 2>/dev/null || true
docker cp /root/webapi-v2/. macau-lottery-webapi:/app/
docker exec macau-lottery-webapi rm -rf /app/Data 2>/dev/null || true
docker exec macau-lottery-webapi mkdir -p /app/data
docker cp /root/VotingSystem-clean.db macau-lottery-webapi:/app/data/VotingSystem.db
echo "=== Final files in container ==="
docker exec macau-lottery-webapi ls -la /app/data/VotingSystem.db /app/MacauLottery_WebAPI.dll

echo "=== Start ==="
docker start macau-lottery-webapi
sleep 15
echo "=== Status ==="
docker ps --filter name=macau-lottery-webapi
echo "=== Last 50 logs ==="
docker logs --tail 50 macau-lottery-webapi 2>&1
echo "===== ALL DONE ====="
