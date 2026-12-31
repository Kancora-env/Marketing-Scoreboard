CREATE VIEW v_channel_monthly AS
WITH spend AS (
  SELECT substr(day,1,7) AS month, platform AS channel, SUM(spend) AS spend, SUM(clicks) AS clicks,
         SUM(impressions) AS impressions, SUM(platform_conversions) AS platform_conv
  FROM ad_daily GROUP BY 1,2),
l AS (
  SELECT substr(created_date,1,7) AS month, channel, COUNT(*) AS leads, SUM(status IN ('sql','won')) AS sql_leads,
         SUM(status='won') AS won, COALESCE(SUM(CASE WHEN status='won' THEN deal_value END),0) AS revenue
  FROM leads WHERE is_repeat=0 GROUP BY 1,2),
keys AS (SELECT month, channel FROM spend UNION SELECT month, channel FROM l)
SELECT k.month, k.channel, ROUND(COALESCE(s.spend,0),2) AS spend, COALESCE(s.clicks,0) AS clicks,
       COALESCE(s.impressions,0) AS impressions, ROUND(COALESCE(s.platform_conv,0),1) AS platform_conv,
       COALESCE(l.leads,0) AS leads, COALESCE(l.sql_leads,0) AS sql_leads, COALESCE(l.won,0) AS won,
       ROUND(COALESCE(l.revenue,0),2) AS revenue
FROM keys k
LEFT JOIN spend s ON s.month=k.month AND s.channel=k.channel
LEFT JOIN l ON l.month=k.month AND l.channel=k.channel;

CREATE VIEW v_channel_summary AS
SELECT m.channel, ROUND(SUM(m.spend),2) AS spend, SUM(m.leads) AS leads, SUM(m.sql_leads) AS sql_leads, SUM(m.won) AS won,
       ROUND(SUM(m.revenue),2) AS revenue,
       CASE WHEN SUM(m.spend)>0 THEN ROUND(SUM(m.spend)/NULLIF(SUM(m.leads),0),2) END AS cpl,
       CASE WHEN SUM(m.spend)>0 THEN ROUND(SUM(m.revenue)/SUM(m.spend),2) END AS roas,
       COALESCE((SELECT SUM(sessions) FROM sessions_daily s WHERE s.channel=m.channel),0) AS sessions,
       COALESCE((SELECT SUM(engaged_sessions) FROM sessions_daily s WHERE s.channel=m.channel),0) AS engaged_sessions
FROM v_channel_monthly m GROUP BY m.channel;

CREATE VIEW v_campaign_summary AS
WITH a AS (
  SELECT campaign_key, platform, MIN(campaign) AS campaign, SUM(spend) AS spend, SUM(clicks) AS clicks,
         SUM(platform_conversions) AS platform_conv
  FROM ad_daily GROUP BY campaign_key, platform),
l AS (
  SELECT campaign_key, COUNT(*) AS leads, SUM(status IN ('sql','won')) AS sql_leads, SUM(status='won') AS won,
         COALESCE(SUM(CASE WHEN status='won' THEN deal_value END),0) AS revenue
  FROM leads WHERE is_repeat=0 GROUP BY campaign_key)
SELECT a.platform, a.campaign, ROUND(a.spend,2) AS spend, a.clicks, COALESCE(l.leads,0) AS leads,
       COALESCE(l.sql_leads,0) AS sql_leads, COALESCE(l.won,0) AS won, ROUND(COALESCE(l.revenue,0),2) AS revenue,
       ROUND(a.spend/NULLIF(l.leads,0),2) AS cpl, ROUND(COALESCE(l.revenue,0)/a.spend,2) AS roas,
       ROUND(a.platform_conv,1) AS platform_conv
FROM a LEFT JOIN l ON l.campaign_key=a.campaign_key;

CREATE VIEW v_platform_vs_crm_monthly AS
SELECT month, ROUND(SUM(platform_conv),1) AS platform_conv,
       SUM(CASE WHEN channel IN ('google_ads','meta_ads') THEN leads END) AS crm_paid_leads
FROM v_channel_monthly GROUP BY month;

CREATE VIEW v_kpi_headline AS
SELECT
 (SELECT ROUND(SUM(spend),2) FROM ad_daily) AS spend,
 (SELECT COUNT(*) FROM leads WHERE is_repeat=0) AS leads,
 (SELECT COUNT(*) FROM leads WHERE is_repeat=0 AND channel IN ('google_ads','meta_ads')) AS paid_leads,
 (SELECT ROUND((SELECT SUM(spend) FROM ad_daily)/NULLIF((SELECT COUNT(*) FROM leads WHERE is_repeat=0 AND channel IN ('google_ads','meta_ads')),0),2)) AS paid_cpl,
 (SELECT ROUND(COALESCE(SUM(CASE WHEN status='won' THEN deal_value END),0),2) FROM leads WHERE is_repeat=0 AND channel IN ('google_ads','meta_ads')) AS paid_revenue,
 (SELECT SUM(status='won') FROM leads WHERE is_repeat=0 AND channel IN ('google_ads','meta_ads')) AS paid_won,
 (SELECT ROUND(SUM(platform_conversions),1) FROM ad_daily) AS platform_conv;
