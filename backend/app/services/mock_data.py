from app.models.schemas import (
    CurrentDocumentResponse,
    DocumentSettingsResponse,
    QaMockResponse,
    QuizMockResponse,
    QuizOptionResponse,
    RetrievalProviderOptionResponse,
    SettingsMockResponse,
    SourceResponse,
    WrongQuestionDetailResponse,
    WrongQuestionListItemResponse,
    DeepseekSettingsResponse,
    RetrievalSettingsResponse,
    AdvancedRetrievalResponse,
)


CURRENT_DOCUMENT = CurrentDocumentResponse(
    id="doc-001",
    title="深度学习导论.pdf",
    totalPages=64,
    parsedPages=12,
    chunkCount=48,
    status="processing",
)

SOURCES = [
    SourceResponse(
        id="source-001",
        documentTitle="深度学习入门：基于 Python 的理论与实现.pdf",
        page=87,
        section="第四章 神经网络的学习",
        excerpt="神经网络的学习中的“指标”称为损失函数（loss function）。这个损失函数可以使用任意函数，但一般用均方误差和交叉熵误差等。",
    ),
    SourceResponse(
        id="source-002",
        documentTitle="深度学习入门：基于 Python 的理论与实现.pdf",
        page=89,
        section="第四章 神经网络的学习",
        excerpt="除了均方误差之外，交叉熵误差（cross entropy error）也经常被用作损失函数。",
    ),
    SourceResponse(
        id="source-quiz-001",
        documentTitle="多媒体学习的认知原理.pdf",
        page=45,
        section="第 3 段",
        excerpt="认知负荷主要分为三类：内在认知负荷取决于学习材料本身的复杂程度和学习者的先验知识；外在认知负荷由不良的教学设计引起；相关认知负荷则与图式的构建和自动化有关。",
    ),
    SourceResponse(
        id="source-review-001",
        documentTitle="分布式系统设计原理.pdf",
        page=102,
        section="第四章：微服务架构模式",
        excerpt="微服务的主要挑战在于治理，但其带来的独立部署能力是现代云原生应用中不可忽视的优势。",
    ),
]

QA_MOCK = QaMockResponse(
    question="请基于《深度学习入门：基于 Python 的理论与实现》第四章的内容，解释一下什么是损失函数，并举例说明。",
    answer="在神经网络的学习中，损失函数是衡量当前模型输出与监督数据之间偏差程度的指标，用来判断网络表现是否还需要继续优化。\n\n损失函数表示神经网络性能的“恶劣程度”，也可以理解为当前网络对监督数据在多大程度上不拟合、不一致。\n\n均方误差通常用于回归问题，关注模型预测值与真实值之间的平方差。交叉熵误差通常用于分类问题，更适合衡量正确类别概率分布的偏离程度。",
    citationIds=["source-001", "source-002"],
)

QUIZ_MOCK = QuizMockResponse(
    id="quiz-001",
    title="当前测验：认知负荷理论",
    description="测试你对多媒体学习原则的理解。",
    progressText="第 1 / 5 题",
    question="根据斯威勒的认知负荷理论，以下哪种负荷是由学习材料本身的固有复杂性引起的，且在不改变学习目标的情况下无法直接降低？",
    options=[
        QuizOptionResponse(key="A", text="外在认知负荷"),
        QuizOptionResponse(key="B", text="内在认知负荷"),
        QuizOptionResponse(key="C", text="相关认知负荷"),
        QuizOptionResponse(key="D", text="交互认知负荷"),
    ],
    selectedOption="B",
    correctAnswer="B",
    sourceIds=["source-quiz-001"],
)

WRONG_QUESTION_LIST = [
    WrongQuestionListItemResponse(
        id="wrong-001",
        question="在设计系统架构时，微服务相比单体应用的主要优势是什么？",
        userAnswer="A",
        correctAnswer="B",
    )
]

WRONG_QUESTION_DETAIL = WrongQuestionDetailResponse(
    id="wrong-001",
    question="在设计系统架构时，微服务相比单体应用的主要优势是什么？",
    options=[
        QuizOptionResponse(key="A", text="降低了系统的整体复杂度，使得部署和维护更加简单直接。"),
        QuizOptionResponse(key="B", text="提高了系统的可扩展性和独立部署能力，便于按模块独立演进。"),
        QuizOptionResponse(key="C", text="消除了服务间通信的网络延迟问题。"),
        QuizOptionResponse(key="D", text="强制所有服务使用相同的编程语言和技术栈。"),
    ],
    userAnswer="A",
    correctAnswer="B",
    explanation="微服务架构并不能降低整体复杂度，相反，它往往会引入分布式系统的复杂性，如网络延迟、数据一致性和服务发现等。其核心优势在于解耦：将大型单体应用拆分为小型、独立的服务，使得各个服务可以独立扩展、独立部署，并便于按模块持续演进。",
    reviewSuggestion="你似乎将微服务的“业务解耦”与“系统复杂度降低”混淆。建议复习单体架构与微服务的对比图表。",
    relatedPoints=["CAP 定理", "服务发现", "独立部署"],
    sourceIds=["source-review-001"],
)

SETTINGS_MOCK = SettingsMockResponse(
    deepseek=DeepseekSettingsResponse(
        apiBaseUrl="https://api.deepseek.com",
        apiKey="",
        defaultModel="deepseek-v4-flash",
        highQualityModel="deepseek-v4-pro",
        thinkingMode=False,
    ),
    retrieval=RetrievalSettingsResponse(
        currentMode="本地关键词检索",
        advancedRetrieval=AdvancedRetrievalResponse(
            advancedExpandedByDefault=False,
            semanticRetrievalEnabled=False,
            provider="阿里云百炼 text-embedding-v4",
            providerOptions=[
                RetrievalProviderOptionResponse(id="bailian", label="阿里云百炼 text-embedding-v4"),
                RetrievalProviderOptionResponse(id="doubao", label="火山方舟 Doubao-embedding"),
                RetrievalProviderOptionResponse(id="bge-m3", label="本地 BGE-M3"),
            ],
            apiBaseUrl="https://dashscope.aliyuncs.com/compatible-mode/v1",
            apiKey="",
            modelName="text-embedding-v4",
            topK=6,
            chunkSize=800,
            chunkOverlap=120,
        ),
    ),
    documentSettings=DocumentSettingsResponse(
        storagePath="~/Documents/zhifan/documents",
        localIndexPath="~/Documents/zhifan/indexes",
        autoExtractMetadata=True,
    ),
)
