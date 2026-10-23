import { Link } from 'react-router-dom';
import type { InsightScope } from './service';
import { Icon } from '../../components/ui/icons';
export function PrivateInsight({scope}:{scope:InsightScope;relationshipId?:string}){
 return <Link className="review-inline-link" to={'/settings/reviews/'+scope}><Icon name="cards" size={20}/><span>{scope==='memo'?'我的生活来信':'我的情绪回顾'}</span><Icon name="next" size={16}/></Link>;
}
