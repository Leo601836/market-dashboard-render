import re


def entries(text):
    return dict(line.strip().split("|", 1) for line in text.strip().splitlines())


BOARD_NAMES = entries("""
China's Terrific|中概精选（富途主题）
HALO|重资产低淘汰主题
IT服务II|信息技术服务（二级）
ARK ETF合集|方舟投资基金合集
Accident &Health Insurance|意外与健康保险
Advertising|广告
Aerospace|航空航天
Agricultural Chemicals|农用化学品
Air Freight/Delivery Services|航空货运与快递
Aluminum|铝业
Apparel|服装
Auto & Home Supply Stores|汽车与家居用品零售
Auto Manufacturing|汽车制造
Auto Parts:O.E.M.|汽车原厂零部件
Automotive Aftermarket|汽车后市场
Banks|银行
Beverages (Production/Distribution)|饮料生产与经销
Biotechnology: Biological Products (No Diagnostic Substances)|生物制品（不含诊断试剂）
Biotechnology: Commercial Physical & Biological Resarch|商业物理与生物研究
Biotechnology: Electromedical & Electrotherapeutic Apparatus|电子医疗与电疗设备
Biotechnology: In Vitro & In Vivo Diagnostic Substances|体外与体内诊断试剂
Biotechnology: Laboratory Analytical Instruments|实验室分析仪器
Biotechnology: Pharmaceutical Preparations|药物制剂
Blank Checks|空白支票公司
Books|图书出版与销售
Broadcasting|广播电视
Building Materials|建筑材料
Building Products|建筑用品
Building operators|楼宇运营
Business Services|商业服务
Cable & Other Pay Television Services|有线与付费电视
Catalog/Specialty Distribution|目录与专业商品经销
Clothing/Shoe/Accessory Stores|服装鞋类与配饰零售
Coal Mining|煤炭开采
Commercial Banks|商业银行
Computer Communications Equipment|计算机通信设备
Computer Manufacturing|计算机制造
Computer Software: Prepackaged Software|成品软件
Computer Software: Programming Data Processing|软件开发与数据处理
Computer peripheral equipment|计算机外围设备
Construction/Ag Equipment/Trucks|建筑及农业设备与卡车
Consumer Electronics/Appliances|消费电子与家用电器
Consumer Electronics/Video Chains|消费电子与影音连锁零售
Consumer Specialties|消费专用品
Containers/Packaging|容器与包装
Department/Specialty Retail Stores|百货与专业零售
Diversified Commercial Services|综合商业服务
Diversified Financial Services|综合金融服务
Durable Goods|耐用品
EDP Services|电子数据处理服务
Electric Utilities: Central|电力公用事业
Electrical Products|电气产品
Electronic Components|电子元器件
Electronics Distribution|电子产品分销
Engineering & Construction|工程与建筑
Environmental Services|环境服务
Farming/Seeds/Milling|农业种植、种子与粮食加工
Finance Companies|金融公司
Finance/Investors Services|投资者服务
Finance: Consumer Services|消费金融服务
Fluid Controls|流体控制设备
Food Chains|食品连锁零售
Food Distributors|食品分销
Forest Products|林产品
Garments and Clothing|成衣与服饰
General Bldg Contractors - Nonresidential Bldgs|非住宅建筑承包
Home Furnishings|家居用品
Homebuilding|住宅建筑
Hospital/Nursing Management|医院与护理机构运营
Hotels/Resorts|酒店与度假村
Industrial Machinery/Components|工业机械与零部件
Industrial Specialties|工业专用品
Integrated Freight & Logistics|综合货运与物流
Integrated oil Companies|综合石油公司
Investment Bankers/Brokers/Service|投资银行、证券经纪与服务
Investment Managers|投资管理
Life Insurance|人寿保险
Major Banks|大型银行
Major Chemicals|基础化学品
Managed Health Care|管理式医疗服务
Marine Transportation|海运
Meat/Poultry/Fish|肉类、禽类与水产品
Medical Electronics|医疗电子设备
Medical Specialities|医疗专用品
Medical/Dental Instruments|医疗与牙科器械
Medical/Nursing Services|医疗与护理服务
Medicinal Chemicals and Botanical Products|医药化学品与植物药
Metal Fabrications|金属制品
Metal Mining|金属矿业
Military/Government/Technical|军政与技术服务
Mining & Quarrying of Nonmetallic Minerals (No Fuels)|非金属矿开采（不含燃料）
Misc Corporate Leasing Services|其他企业租赁服务
Misc Health and Biotechnology Services|其他医疗与生物技术服务
Miscellaneous manufacturing industries|其他制造业
Motor Vehicles|机动车
Movies/Entertainment|影视与娱乐
Multi-Sector Companies|多元化企业
Natural Gas Distribution|天然气分销
Newspapers/Magazines|报刊杂志
Office Equipment/Supplies/Services|办公设备、用品与服务
Oil & Gas Production|石油与天然气开采
Oil Refining/Marketing|炼油与油品销售
Oil and Gas Field Machinery|油气田机械
Oil/Gas Transmission|油气输送
Oilfield Services/Equipment|油田服务与设备
Ophthalmic Goods|眼科用品
Ordnance And Accessories|军械与配件
Other Consumer Services|其他消费服务
Other Metals and Minerals|其他金属与矿产
Other Pharmaceuticals|其他制药
Other Specialty Stores|其他专业零售
Other Transportation|其他运输
Package Goods/Cosmetics|日用包装商品与化妆品
Packaged Foods|包装食品
Paints/Coatings|油漆与涂料
Paper|造纸
Pharmaceuticals and Biotechnology|制药与生物技术
Plastic Products|塑料制品
Pollution Control Equipment|污染治理设备
Power Generation|发电
Precious Metals|贵金属
Precision Instruments|精密仪器
Professional Services|专业服务
Professional and commerical equipment|专业与商用设备
Property-Casualty Insurers|财产与意外险
Publishing|出版
RETAIL: Building Materials|建材零售
Radio And Television Broadcasting And Communications Equipment|广播电视与通信设备
Railroads|铁路
Real Estate Investment Trusts|房地产投资信托
Recreational Games/Products/Toys|娱乐用品、游戏与玩具
Rental/Leasing Companies|租赁公司
Restaurants|餐饮
Retail-Auto Dealers and Gas Stations|汽车经销与加油站
Retail-Drug Stores and Proprietary Stores|药品与专卖零售
Retail: Computer Software & Peripheral Equipment|软件与计算机外设零售
Savings Institutions|储蓄机构
Semiconductors|半导体
Services-Misc. Amusement & Recreation|其他休闲娱乐服务
Shoe Manufacturing|制鞋
Specialty Chemicals|特种化学品
Specialty Foods|特色食品
Specialty Insurers|专业保险
Steel/Iron Ore|钢铁与铁矿石
Telecommunications|电信服务
Telecommunications Equipment|通信设备
Textiles|纺织
Tobacco|烟草
Tools/Hardware|工具与五金
Transportation Services|运输服务
Trucking Freight/Courier Services|公路货运与快递
Trusts Except Educational Religious and Charitable|商业信托（不含教育、宗教与慈善）
Water Sewer Pipeline Comm & Power Line Construction|供排水、通信与电力管线建设
Water Supply|供水
Wholesale Distributors|批发分销
5G|第五代移动通信
5.5G|第五代移动通信增强版
6G|第六代移动通信
AI PC|人工智能个人电脑
AIPC|人工智能个人电脑
AI-PIN|人工智能随身终端
AIGC|生成式人工智能
CRO|医药研发外包
DRG/DIP|医保支付方式改革
ETC|电子不停车收费
F5G|第五代固定网络
GDR|全球存托凭证
IGBT|绝缘栅双极型晶体管
IPV6|第六版互联网协议
MLCC|多层陶瓷电容
MSCI ESG ETFs|明晟环境、社会与治理主题基金
MicroLED|微型发光二极管显示
MiniLED|微型背光显示
OLED|有机发光显示
PM2.5|细颗粒物治理
PTA|精对苯二甲酸
PVC|聚氯乙烯
REITs|房地产投资信托
RWA|现实资产代币化
TMT|科技、媒体与通信
UWB|超宽带通信
VPN|虚拟专用网络
WIFI6|第六代无线局域网
WiFi 6|第六代无线局域网
Web3.0|第三代互联网
eSIM|嵌入式用户识别卡
""")

CALENDAR_NAMES = entries("""
ADP Non-Farm Employment Change|美国私人部门非农就业变动
API Weekly Statistical Bulletin|美国石油协会周度统计报告
Average Hourly Earnings m/m|美国平均时薪环比
Challenger Job Cuts y/y|美国挑战者企业裁员人数同比
Congressional Elections|美国国会选举
Construction Spending m/m|美国营建支出环比
Consumer Credit m/m|美国消费信贷月度变动
Factory Orders m/m|美国工厂订单环比
Final Manufacturing PMI|美国制造业采购经理指数终值
Final Services PMI|美国服务业采购经理指数终值
ISM Manufacturing PMI|美国供应管理协会制造业采购经理指数
ISM Manufacturing Prices|美国供应管理协会制造业物价指数
ISM Services PMI|美国供应管理协会服务业采购经理指数
JOLTS Job Openings|美国职位空缺数
Loan Officer Survey|美国银行信贷员调查
Natural Gas Storage|美国天然气库存周变动
Omdia Total Vehicle Sales|美国汽车销售总量
Prelim Nonfarm Productivity q/q|美国非农生产率季率初值
Prelim Unit Labor Costs q/q|美国单位劳动力成本季率初值
Prelim UoM Consumer Sentiment|美国密歇根大学消费者信心指数初值
Prelim UoM Inflation Expectations|美国密歇根大学通胀预期初值
RCM/TIPP Economic Optimism|美国经济乐观指数
RatingDog Manufacturing PMI|中国民间制造业采购经理指数
RatingDog Services PMI|中国民间服务业采购经理指数
Trade Balance|美国贸易差额
Unemployment Claims|美国初请失业金人数
Federal Reserve issues FOMC statement|美联储发布联邦公开市场委员会声明
Federal Reserve Board issues enforcement action|美联储发布监管执法措施
""")
for english, chinese in {"Barkin": "巴尔金", "Bowman": "鲍曼", "Daly": "戴利", "Hammack": "哈玛克", "Musalem": "穆萨莱姆", "Williams": "威廉姆斯"}.items():
    CALENDAR_NAMES["FOMC Member " + english + " Speaks"] = "美联储官员" + chinese + "讲话"

PHRASES = entries("""
AI医疗|人工智能医疗
AI应用|人工智能应用
AI手机|人工智能手机
AI智能体|人工智能智能体
AI次新股|人工智能次新股
AI眼镜|人工智能眼镜
AI算力|人工智能算力
AI芯片|人工智能芯片
AI营销|人工智能营销
AI视频|人工智能视频
AI语料|人工智能语料
多模态AI|多模态人工智能
物理AI|物理人工智能
智谱AI|智谱人工智能
秘塔AI|秘塔人工智能
中国AI 50|中国人工智能五十强
5G 通信|第五代移动通信
5G概念|第五代移动通信概念
6G概念|第六代移动通信概念
IT服务|信息技术服务
证券IT|证券信息技术
3D打印|三维打印
3D摄像头|三维摄像头
3D玻璃|三维玻璃
裸眼3D|裸眼三维显示
AI PC|人工智能个人电脑
BC电池|背接触电池
HJT/HIT电池|异质结电池
TOPCON电池|隧穿氧化层钝化接触电池
TOPCon电池|隧穿氧化层钝化接触电池
CAR-T疗法|嵌合抗原受体细胞疗法
CIPS概念|人民币跨境支付系统概念
CPU概念|中央处理器概念
EDA设计软件|电子设计自动化软件
EDR概念|汽车事件数据记录系统概念
ERP概念|企业资源规划概念
ESG概念|环境、社会与治理概念
F5G概念|第五代固定网络概念
HEPS概念|高能同步辐射光源概念
IDC概念|互联网数据中心概念
K12教育|基础教育
LED概念|发光二极管概念
MCU芯片|微控制器芯片
MLCC概念|多层陶瓷电容概念
MLOps概念|机器学习运维概念
MR头显|混合现实头戴设备
MSCI概念|明晟指数概念
NFT文交所|非同质化代币文化交易所
NFT概念|非同质化代币概念
O2O概念|线上线下融合概念
OLED概念|有机发光显示概念
PCB概念|印制电路板概念
PEEK材料|聚醚醚酮材料
PET铜箔|聚酯复合铜箔
PLC概念|可编程逻辑控制器概念
POE胶膜|聚烯烃弹性体胶膜
PPP概念|政府与社会资本合作概念
PPP模式|政府与社会资本合作模式
PTFE概念|聚四氟乙烯概念
PVDF概念|聚偏氟乙烯概念
QFII重仓|合格境外机构投资者重仓
RCEP概念|区域全面经济伙伴关系概念
RCS富媒体通信|富媒体通信
SOL储备概念|索拉纳储备概念
SaaS概念|软件即服务概念
ST板块|特别处理股票
ST概念|特别处理股票概念
专业REITs|专业房地产投资信托
住宅REITs|住宅房地产投资信托
办公室REITs|办公楼房地产投资信托
医疗设施REITs|医疗设施房地产投资信托
多元化REITs|多元化房地产投资信托
工业REITs|工业房地产投资信托
抵押贷款REITs|抵押贷款房地产投资信托
酒店与旅馆REITs|酒店与旅馆房地产投资信托
零售REITs|零售房地产投资信托
长寿药NMN|烟酰胺单核苷酸概念
高带宽存储器HBM|高带宽存储器
Forex Factory|外汇工厂
Bureau of Economic Analysis|美国经济分析局
Bureau of Labor Statistics|美国劳工统计局
Institute for Supply Management|美国供应管理协会
University of Michigan|密歇根大学
International Energy Agency|国际能源署
Energy Information Administration|美国能源信息署
Bank of England|英国央行
European Central Bank|欧洲央行
WTI|西得克萨斯原油
ETF|交易所交易基金
ADP|美国自动数据处理公司
ISM|美国供应管理协会
""")


def curated(value):
    exact = BOARD_NAMES.get(value) or CALENDAR_NAMES.get(value)
    if exact:
        return exact
    months = {name.lower(): str(i) for i, name in enumerate(("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"), 1)}
    release = re.fullmatch(r"(Personal Income and Outlays|Gross Domestic Product)[,\s]+([A-Za-z]+)\s+(20\d{2})", value)
    if release and release[2].lower() in months:
        name = "美国个人收入与支出" if release[1].startswith("Personal") else "美国国内生产总值"
        return name + "（" + release[3] + "年" + months[release[2].lower()] + "月）"
    return None
