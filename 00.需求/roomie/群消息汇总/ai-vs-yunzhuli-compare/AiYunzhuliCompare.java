import java.sql.*;
import java.util.*;

/**
 * AI 自动回复 vs 云助理回复 对比工具（测试库 agenda）。
 *
 * <p>两边的数据源：
 * <ul>
 *   <li>AI 侧：roomie_msg_issue(source=1 影子链问题行) + roomie_msg_answer(按 issue_id upsert 的回复存档)</li>
 *   <li>云助理侧：roomie_group_message 原始群消息（sender_id=20090135 黄佳丽）</li>
 * </ul>
 *
 * <p>为什么不能直接 join：影子链问题行 group_message_ids 恒空、没有 msgKey/sessionId；
 * issue_time 对回放数据是「回放处理时间」而非真实提问时间，时间锚定失效。
 * 所以用「同群 + 同发送人 + 业主名 LIKE + 2-gram 重叠打分」锚定提问消息，
 * 再取提问之后同群第一条云助理消息（6 小时窗口）做对比。
 *
 * <p>运行：
 *   javac -cp ~/.m2/repository/mysql/mysql-connector-java/8.0.18/mysql-connector-java-8.0.18.jar AiYunzhuliCompare.java
 *   java  -cp .:~/.m2/repository/mysql/mysql-connector-java/8.0.18/mysql-connector-java-8.0.18.jar AiYunzhuliCompare > ai-vs-yunzhuli.tsv
 * 输出 TSV 可直接用 Excel/飞书表格打开。锚定得分低的行（score<3）和主题分低的云助理回复
 * 建议人工复核（首轮跑通的锚定是启发式，不是精确对应）。
 */
public class AiYunzhuliCompare {

    static final String URL = "jdbc:mysql://m10666.mars.test.mysql.ljnode.com:10666/agenda?tinyInt1isBit=false&useSSL=false&serverTimezone=Asia/Shanghai&characterEncoding=utf8";
    static final String USER = "root";
    static final String PASS = "60E34F0eDb"; // 与 starlord generatorConfig.xml 同源

    /** 云助理 senderId 集合（黄佳丽；罗泽丹 31794230 同群同角色，需要时可加进来） */
    static final Set<String> ASSISTANT_IDS = new HashSet<>(Arrays.asList("20090135"));
    /** 云助理回复窗口：提问后多少小时内取第一条（超出视为答别的问题，不配） */
    static final long REPLY_WINDOW_HOURS = 6;
    /** 锚定得分低于该值标记「低分需复核」 */
    static final int LOW_ANCHOR_SCORE = 3;

    public static void main(String[] args) throws Exception {
        try (Connection c = DriverManager.getConnection(URL, USER, PASS)) {
            List<Row> rows = loadAndAnchor(c);
            print(rows);
        }
    }

    // ==================== 数据模型 ====================

    static class Issue {
        long id;
        String groupId;
        String senderId;
        String senderName;
        String homeowner;
        String detail;   // LLM 提取的问题描述
        String aiReply;  // AI 回复存档
    }

    static class Message {
        long id;
        Timestamp msgTime;
        String text;
    }

    static class Row {
        Issue issue;
        Message question;    // 锚定的提问消息，可为 null
        int anchorScore;
        Message reply;       // 云助理回复，可为 null
        int replyTopicScore; // 回复与问题的主题相关分，低分=可能答的是别的问
    }

    // ==================== 主逻辑 ====================

    static List<Row> loadAndAnchor(Connection c) throws Exception {
        List<Row> rows = new ArrayList<>();
        String sql = "SELECT i.id, i.group_id, i.sender_id, i.sender_name, i.homeowner_name, i.detail, a.reply_detail " +
                     "FROM roomie_msg_issue i JOIN roomie_msg_answer a ON a.issue_id = i.id " +
                     "WHERE i.source = 1 ORDER BY i.id";
        try (Statement s = c.createStatement(); ResultSet r = s.executeQuery(sql)) {
            while (r.next()) {
                Issue issue = new Issue();
                issue.id = r.getLong("id");
                issue.groupId = r.getString("group_id");
                issue.senderId = r.getString("sender_id");
                issue.senderName = r.getString("sender_name");
                issue.homeowner = trimToEmpty(r.getString("homeowner_name"));
                issue.detail = r.getString("detail");
                issue.aiReply = r.getString("reply_detail");
                rows.add(buildRow(c, issue));
            }
        }
        return rows;
    }

    /** 单行锚定：候选消息打分 → 取云助理回复 */
    static Row buildRow(Connection c, Issue issue) throws Exception {
        Row row = new Row();
        row.issue = issue;

        // 候选：同群 + 同发送人，业主名非空时用 LIKE 过滤（覆盖 93.5%），空则全量打分
        List<Message> candidates = new ArrayList<>();
        String candSql = issue.homeowner.isEmpty()
                ? "SELECT id, msg_time, text_content FROM roomie_group_message WHERE group_id=? AND sender_id=? AND media_type='TEXT'"
                : "SELECT id, msg_time, text_content FROM roomie_group_message WHERE group_id=? AND sender_id=? AND media_type='TEXT' AND text_content LIKE ?";
        try (PreparedStatement p = c.prepareStatement(candSql)) {
            p.setString(1, issue.groupId);
            p.setString(2, issue.senderId);
            if (!issue.homeowner.isEmpty()) p.setString(3, "%" + issue.homeowner + "%");
            try (ResultSet r = p.executeQuery()) {
                while (r.next()) {
                    Message m = new Message();
                    m.id = r.getLong("id");
                    m.msgTime = r.getTimestamp("msg_time");
                    m.text = trimToEmpty(r.getString("text_content"));
                    candidates.add(m);
                }
            }
        }

        // 2-gram 重叠打分取最佳（同分取时间最新，贴近追问场景）
        Message best = null;
        int bestScore = -1;
        for (Message m : candidates) {
            int score = bigramOverlap(issue.detail, m.text);
            if (score > bestScore || (score == bestScore && best != null && m.msgTime.after(best.msgTime))) {
                bestScore = score;
                best = m;
            }
        }
        row.question = best;
        row.anchorScore = bestScore;

        // 云助理回复：同群、提问后、窗口内、第一条
        if (best != null) {
            String replySql = "SELECT id, msg_time, text_content, media_type FROM roomie_group_message " +
                              "WHERE group_id=? AND sender_id IN (" + placeholders(ASSISTANT_IDS.size()) + ") " +
                              "AND msg_time > ? AND msg_time <= ? ORDER BY msg_time ASC LIMIT 1";
            try (PreparedStatement p = c.prepareStatement(replySql)) {
                int idx = 1;
                p.setString(idx++, issue.groupId);
                for (String aid : ASSISTANT_IDS) p.setString(idx++, aid);
                p.setTimestamp(idx++, best.msgTime);
                p.setTimestamp(idx, new Timestamp(best.msgTime.getTime() + REPLY_WINDOW_HOURS * 3600_000L));
                try (ResultSet r = p.executeQuery()) {
                    if (r.next()) {
                        Message reply = new Message();
                        reply.id = r.getLong("id");
                        reply.msgTime = r.getTimestamp("msg_time");
                        String media = trimToEmpty(r.getString("media_type"));
                        String text = trimToEmpty(r.getString("text_content"));
                        reply.text = "TEXT".equals(media) ? text : "<" + media + ">";
                        row.reply = reply;
                        row.replyTopicScore = bigramOverlap(issue.detail, text);
                    }
                }
            }
        }
        return row;
    }

    // ==================== 输出 ====================

    static void print(List<Row> rows) {
        String[] head = {"issue_id", "提问人", "业主", "锚定分", "提问时间", "提问原文(锚定消息)",
                "问题(LLM提取)", "AI回复", "云助理回复", "云助理回复时间", "回复主题分"};
        System.out.println(String.join("\t", head));

        int anchored = 0, lowAnchor = 0, replied = 0, lowTopic = 0;
        for (Row row : rows) {
            Issue i = row.issue;
            String qTime = row.question == null ? "" : ts(row.question.msgTime);
            String qText = nvl(row.question == null ? "【未锚定】" : row.question.text);
            String replyText = nvl(row.reply == null ? "【无同群回复】" : row.reply.text);
            String replyTime = row.reply == null ? "" : ts(row.reply.msgTime);
            String replyScore = row.reply == null ? "" : String.valueOf(row.replyTopicScore);

            if (row.question != null) anchored++;
            if (row.question != null && row.anchorScore < LOW_ANCHOR_SCORE) lowAnchor++;
            if (row.reply != null) replied++;
            if (row.reply != null && row.replyTopicScore < LOW_ANCHOR_SCORE) lowTopic++;

            String[] fields = {String.valueOf(i.id), nvl(i.senderName), nvl(i.homeowner),
                    row.question == null ? "-" : String.valueOf(row.anchorScore), qTime, qText,
                    nvl(i.detail), nvl(i.aiReply), replyText, replyTime, replyScore};
            System.out.println(String.join("\t", fields));
        }

        System.err.println(String.format("共 %d 条（source=1 且有 AI 回复存档）；锚定到提问消息 %d 条（低分需复核 %d）；配到同群云助理回复 %d 条（主题分低需复核 %d）",
                rows.size(), anchored, lowAnchor, replied, lowTopic));
    }

    // ==================== 工具函数 ====================

    /** 2-gram 重叠计数（去空白后按字符对匹配，中文场景比词匹配稳） */
    static int bigramOverlap(String a, String b) {
        if (a == null || b == null) return 0;
        a = a.replaceAll("\\s+", "");
        b = b.replaceAll("\\s+", "");
        Set<String> sa = new HashSet<>();
        for (int i = 0; i + 1 < a.length(); i++) sa.add(a.substring(i, i + 2));
        int score = 0;
        for (int i = 0; i + 1 < b.length(); i++) if (sa.contains(b.substring(i, i + 2))) score++;
        return score;
    }

    static String placeholders(int n) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < n; i++) sb.append(i == 0 ? "?" : ",?");
        return sb.toString();
    }

    static String nvl(String s) {
        return s == null ? "" : s.replace('\t', ' ').replace('\n', ' ');
    }

    static String trimToEmpty(String s) {
        return s == null ? "" : s.trim();
    }

    static String ts(Timestamp t) {
        return new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss").format(t);
    }
}

